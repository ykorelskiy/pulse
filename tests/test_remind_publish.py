"""Unit tests verifying remind_publish fallback logic."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from pulse.jobs.remind_publish import run_remind_publish


@pytest.mark.asyncio
async def test_remind_publish_sends_alert_when_no_site_issue_exists() -> None:
    mock_client = MagicMock()
    mock_select = MagicMock()
    mock_eq = MagicMock()
    mock_execute = MagicMock()

    mock_execute.return_value = MagicMock(data=[])
    mock_eq.return_value = MagicMock(execute=mock_execute)
    mock_select.return_value = MagicMock(eq=mock_eq)
    mock_client.table.return_value = MagicMock(select=mock_select)

    mock_bot = AsyncMock()
    mock_bot.send_message = MagicMock()

    with patch("pulse.jobs.remind_publish.get_supabase_client", return_value=mock_client), \
         patch("pulse.jobs.remind_publish.Bot", return_value=mock_bot), \
         patch("pulse.jobs.remind_publish.get_config") as mock_cfg:
        
        mock_settings = MagicMock()
        mock_settings.PULSE_ENV = "development"
        mock_settings.LOG_LEVEL = "INFO"
        mock_settings.ADMIN_CHAT_ID = 1013912602
        mock_settings.TELEGRAM_BOT_TOKEN = "test_token"
        mock_cfg.return_value.settings = mock_settings

        await run_remind_publish(minutes_left=30)

        assert mock_bot.send_message.called
        call_kwargs = mock_bot.send_message.call_args[1]
        assert call_kwargs["chat_id"] == 1013912602
        assert "Обложка НЕ загружена" in call_kwargs["text"]
