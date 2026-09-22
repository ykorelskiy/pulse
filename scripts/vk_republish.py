"""One-off script: republish missing VK posts for 2026-09-08 to 2026-09-12."""

import asyncio
from datetime import datetime, timezone

from pulse.db.client import get_supabase_client
from pulse.logging import configure_logging, get_logger
from pulse.publisher.vk import VKPublisher

DATES_TO_PUBLISH = [
    "2026-09-08",
    "2026-09-09",
    "2026-09-10",
    "2026-09-11",
    "2026-09-12",
]

SUPABASE_STORAGE_BASE = "https://zyoznyeqvorhztrpgdjw.supabase.co/storage/v1/object/public/pulse-covers"
PAUSE_BETWEEN_POSTS = 30  # seconds


async def main():
    configure_logging(env="production", log_level="INFO")
    logger = get_logger("vk_republish")

    client = get_supabase_client()
    vk = VKPublisher()

    success_count = 0
    fail_count = 0

    for date_str in DATES_TO_PUBLISH:
        logger.info("processing_date", date=date_str)
        print(f"\n{'='*60}")
        print(f"📅 Обработка выпуска: {date_str}")

        # Fetch issue from DB
        res = client.table("site_issues").select("*").eq("issue_date", date_str).execute()
        rows = res.data or []

        if not rows:
            print(f"  ⚠️ Выпуск не найден в БД, пропускаю")
            continue

        row = rows[0]
        image_path = row.get("image_path")
        news_items = row.get("news") or []

        if not image_path:
            print(f"  ⚠️ Нет обложки, пропускаю")
            continue

        img_url = f"{SUPABASE_STORAGE_BASE}/{image_path}"
        vk_text = vk.format_vk_post_text(date_str=date_str, news_items=news_items)

        print(f"  🖼 Обложка: {image_path}")
        print(f"  📰 Новостей: {len(news_items)}")
        print(f"  🚀 Публикую в VK...")

        try:
            vk_url = await vk.publish_issue(image_input=img_url, text=vk_text)
            print(f"  ✅ Опубликовано: {vk_url}")
            logger.info("vk_republish_success", date=date_str, url=vk_url)

            # Update DB status
            client.table("site_issues").update({
                "published": True,
                "status": "published",
                "published_at": datetime.now(timezone.utc).isoformat(),
            }).eq("issue_date", date_str).execute()
            print(f"  📝 Статус в БД обновлён → published")

            success_count += 1
        except Exception as e:
            print(f"  ❌ ОШИБКА: {e}")
            logger.error("vk_republish_failed", date=date_str, error=str(e))
            fail_count += 1

        # Pause between posts to avoid Flood Control
        if date_str != DATES_TO_PUBLISH[-1]:
            print(f"  ⏳ Пауза {PAUSE_BETWEEN_POSTS} секунд...")
            await asyncio.sleep(PAUSE_BETWEEN_POSTS)

    print(f"\n{'='*60}")
    print(f"🏁 ИТОГО: ✅ {success_count} успешно, ❌ {fail_count} ошибок")


if __name__ == "__main__":
    asyncio.run(main())
