"""Auto-publish job: runs at 20:00 MSK via cron, publishes today's issue to all channels."""

import asyncio
from datetime import datetime, timedelta, timezone
import time
from typing import Any

from aiogram import Bot, types
from aiogram.enums import ParseMode

from pulse.config import get_config
from pulse.db.client import get_supabase_client
from pulse.logging import configure_logging, get_logger
from pulse.publisher.orchestrator import MultiPublisherOrchestrator
from pulse.publisher.site_publisher import get_msk_today, has_valid_cover

_UNPUBLISHED_STATUSES = {None, "", "pending", "awaiting_image"}


async def _notify_publish_skipped(cfg: Any, logger: Any, issue_date: str) -> None:
    """Alert admin in Telegram that today's publication was skipped due to missing cover."""
    target_chat_id = cfg.ADMIN_CHAT_ID
    if not target_chat_id or str(target_chat_id) == "123456789":
        return

    bot = Bot(token=cfg.TELEGRAM_BOT_TOKEN)
    try:
        await bot.send_message(
            chat_id=target_chat_id,
            text=(
                f"❌ **ПУБЛИКАЦИЯ НЕ СОСТОЯЛАСЬ!**\n\n"
                f"Выпуск «Пульс дня — {issue_date}» не опубликован:\n"
                f"🖼 Обложка не была загружена.\n\n"
                f"Загрузите обложку и выполните `/publish` для ручной публикации."
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
    except Exception as e:
        logger.error("failed_sending_skip_alert", error=str(e))
    finally:
        await bot.session.close()


async def run_auto_publish(target_date: str | None = None) -> None:
    """Publish specified or today's issue to all channels (TG, VK, Site) if cover image exists."""
    cfg = get_config().settings
    configure_logging(env=cfg.PULSE_ENV, log_level=cfg.LOG_LEVEL)
    logger = get_logger("pulse.jobs.auto_publish")

    client = get_supabase_client()

    if target_date:
        today_str = target_date
    else:
        today_str = get_msk_today()
        res_today = client.table("site_issues").select("image_path,status").eq("issue_date", today_str).execute()
        today_has_cover = bool(res_today.data and has_valid_cover(res_today.data[0].get("image_path")))
        if not today_has_cover:
            yesterday_str = (datetime.strptime(today_str, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
            res_yest = (
                client.table("site_issues")
                .select("image_path,status,published")
                .eq("issue_date", yesterday_str)
                .execute()
            )
            if res_yest.data:
                yest_row = res_yest.data[0]
                is_never_published = (
                    not yest_row.get("published")
                    and yest_row.get("status") in _UNPUBLISHED_STATUSES
                )
                if is_never_published and has_valid_cover(yest_row.get("image_path")):
                    today_str = yesterday_str

    logger.info("auto_publish_starting", date=today_str)

    res = client.table("site_issues").select("*").eq("issue_date", today_str).execute()
    rows = res.data or []

    if not rows:
        logger.warning("no_issue_found_for_today", date=today_str)
        await _notify_publish_skipped(cfg, logger, today_str)
        return

    row = rows[0]
    image_path = row.get("image_path")

    if not has_valid_cover(image_path):
        logger.info("no_cover_uploaded_skipping_publish", date=today_str)
        await _notify_publish_skipped(cfg, logger, today_str)
        return

    # Check if issue was already published (for cron, skip partially_published as well to prevent duplicates)
    status = row.get("status")
    if status == "published" or (target_date is None and status == "partially_published"):
        logger.info("issue_already_published_skipping_duplicate", date=today_str, status=status)
        return

    # Build image URL with timestamp cache-buster
    ts = int(time.time())
    img_url = f"https://zyoznyeqvorhztrpgdjw.supabase.co/storage/v1/object/public/pulse-covers/{image_path}?v={ts}"
    news_items: list[dict[str, Any]] = row.get("news") or []
    title = row.get("title")

    logger.info("publishing_to_all_channels", date=today_str, news_count=len(news_items))

    orchestrator = MultiPublisherOrchestrator()
    pub_results = await orchestrator.publish_all(
        issue_date=today_str,
        img_url=img_url,
        news_items=news_items,
        title=title,
    )

    # Mark issue status in DB depending on publishing success
    all_success = all(res.get("success", False) for res in pub_results.values())
    final_status = "published" if all_success else "partially_published"

    try:
        client.table("site_issues").update({
            "published": True if all_success else False,
            "status": final_status,
            "published_at": datetime.now(timezone.utc).isoformat(),
        }).eq("issue_date", today_str).execute()
        logger.info("updated_issue_status_in_db", date=today_str, status=final_status, all_success=all_success)
    except Exception as e:
        logger.error("failed_updating_published_status_in_db", error=str(e))

    # Send report to admin
    target_chat_id = cfg.ADMIN_CHAT_ID
    if not target_chat_id or str(target_chat_id) == "123456789":
        logger.warning("admin_chat_id_not_set_skipping_report")
        return

    report_lines = [
        f"🎉 **АВТОПУБЛИКАЦИЯ ВЫПУСКА ОТ {today_str} ЗАВЕРШЕНА!**",
        "",
    ]

    tg = pub_results.get("telegram", {})
    if tg.get("success"):
        report_lines.append(f"✅ **Telegram-канал:** [Перейти к посту]({tg['url']})")
    else:
        report_lines.append(f"❌ **Telegram-канал:** {tg.get('error')}")

    vk = pub_results.get("vk", {})
    if vk.get("success"):
        report_lines.append(f"✅ **ВКонтакте:** [Перейти к посту]({vk['url']})")
    else:
        report_lines.append(f"❌ **ВКонтакте:** {vk.get('error')}")

    site = pub_results.get("website", {})
    if site.get("success"):
        report_lines.append(f"✅ **Веб-сайт:** [Смотреть выпуск]({site['url']})")
    else:
        report_lines.append(f"❌ **Веб-сайт:** {site.get('error')}")

    bot = Bot(token=cfg.TELEGRAM_BOT_TOKEN)
    try:
        await bot.send_message(
            chat_id=target_chat_id,
            text="\n".join(report_lines),
            parse_mode=ParseMode.MARKDOWN,
            link_preview_options=types.LinkPreviewOptions(is_disabled=True),
        )
    except Exception as e:
        logger.error("failed_sending_publish_report", error=str(e))
    finally:
        await bot.session.close()

    logger.info("auto_publish_completed", date=today_str, results=pub_results)


if __name__ == "__main__":
    asyncio.run(run_auto_publish())
