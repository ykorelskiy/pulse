"""Unit tests verifying auto_publish fallback and skip notification logic."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pulse.jobs.auto_publish import run_auto_publish


def _make_mock_supabase(rows_by_date: dict[str, list[dict]]) -> MagicMock:
    """Create mock Supabase client returning rows keyed by issue_date."""
    client = MagicMock()

    def table_side_effect(table_name: str) -> MagicMock:
        tbl = MagicMock()

        def select_side_effect(*_args, **_kwargs) -> MagicMock:
            sel = MagicMock()

            def eq_side_effect(col: str, val: str) -> MagicMock:
                eq_obj = MagicMock()
                eq_obj.execute.return_value = MagicMock(data=rows_by_date.get(val, []))
                return eq_obj

            sel.eq.side_effect = eq_side_effect
            return sel

        tbl.select.side_effect = select_side_effect
        tbl.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
        return tbl

    client.table.side_effect = table_side_effect
    return client


def _make_mock_cfg() -> MagicMock:
    settings = MagicMock()
    settings.PULSE_ENV = "development"
    settings.LOG_LEVEL = "INFO"
    settings.ADMIN_CHAT_ID = 1013912602
    settings.TELEGRAM_BOT_TOKEN = "test_token"
    cfg = MagicMock()
    cfg.settings = settings
    return cfg


@pytest.mark.asyncio
async def test_auto_publish_does_not_republish_partially_published_yesterday() -> None:
    """When today has no row and yesterday is partially_published, alert admin for today instead of republishing."""
    mock_client = _make_mock_supabase({
        "2026-12-06": [],
        "2026-12-05": [{
            "issue_date": "2026-12-05",
            "status": "partially_published",
            "published": False,
            "image_path": "2026/12/05/cover.webp",
        }],
    })
    mock_bot = AsyncMock()
    mock_orchestrator = MagicMock()
    mock_orchestrator.publish_all = AsyncMock()

    with patch("pulse.jobs.auto_publish.get_supabase_client", return_value=mock_client), \
         patch("pulse.jobs.auto_publish.get_msk_today", return_value="2026-12-06"), \
         patch("pulse.jobs.auto_publish.Bot", return_value=mock_bot), \
         patch("pulse.jobs.auto_publish.MultiPublisherOrchestrator", return_value=mock_orchestrator), \
         patch("pulse.jobs.auto_publish.get_config", return_value=_make_mock_cfg()):
        await run_auto_publish()

    mock_orchestrator.publish_all.assert_not_called()
    assert mock_bot.send_message.called
    kwargs = mock_bot.send_message.call_args.kwargs
    assert kwargs["chat_id"] == 1013912602
    assert "ПУБЛИКАЦИЯ НЕ СОСТОЯЛАСЬ" in kwargs["text"]
    assert "2026-12-06" in kwargs["text"]


@pytest.mark.asyncio
async def test_auto_publish_sends_skip_alert_when_today_has_pending_no_cover() -> None:
    """When today's row exists without a valid cover, send skip alert for today."""
    mock_client = _make_mock_supabase({
        "2026-12-06": [{
            "issue_date": "2026-12-06",
            "status": "pending",
            "image_path": "pending",
        }],
        "2026-12-05": [],
    })
    mock_bot = AsyncMock()
    mock_orchestrator = MagicMock()
    mock_orchestrator.publish_all = AsyncMock()

    with patch("pulse.jobs.auto_publish.get_supabase_client", return_value=mock_client), \
         patch("pulse.jobs.auto_publish.get_msk_today", return_value="2026-12-06"), \
         patch("pulse.jobs.auto_publish.Bot", return_value=mock_bot), \
         patch("pulse.jobs.auto_publish.MultiPublisherOrchestrator", return_value=mock_orchestrator), \
         patch("pulse.jobs.auto_publish.get_config", return_value=_make_mock_cfg()):
        await run_auto_publish()

    mock_orchestrator.publish_all.assert_not_called()
    assert mock_bot.send_message.called
    assert "2026-12-06" in mock_bot.send_message.call_args.kwargs["text"]


@pytest.mark.asyncio
async def test_auto_publish_falls_back_to_yesterday_only_when_never_published() -> None:
    """When today has no cover and yesterday is pending with valid cover, publish yesterday's issue."""
    mock_client = _make_mock_supabase({
        "2026-12-06": [],
        "2026-12-05": [{
            "issue_date": "2026-12-05",
            "status": "pending",
            "published": False,
            "image_path": "2026/12/05/cover.webp",
            "news": [{"headline": "Test news"}],
            "title": "Пульс дня — 05.12.2026",
        }],
    })
    mock_bot = AsyncMock()
    mock_orchestrator = MagicMock()
    mock_orchestrator.publish_all = AsyncMock(return_value={
        "telegram": {"success": True, "url": "https://t.me/test/1", "error": None},
        "vk": {"success": True, "url": "https://vk.com/wall-1_1", "error": None},
        "website": {"success": True, "url": "http://localhost:8081/2026/12/05", "error": None},
    })

    with patch("pulse.jobs.auto_publish.get_supabase_client", return_value=mock_client), \
         patch("pulse.jobs.auto_publish.get_msk_today", return_value="2026-12-06"), \
         patch("pulse.jobs.auto_publish.Bot", return_value=mock_bot), \
         patch("pulse.jobs.auto_publish.MultiPublisherOrchestrator", return_value=mock_orchestrator), \
         patch("pulse.jobs.auto_publish.get_config", return_value=_make_mock_cfg()):
        await run_auto_publish()

    mock_orchestrator.publish_all.assert_called_once()
    assert mock_orchestrator.publish_all.call_args.kwargs["issue_date"] == "2026-12-05"
