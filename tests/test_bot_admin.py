"""Unit tests for admin commands in Telegram bot."""

from unittest.mock import MagicMock

from pulse.bot.handlers.admin import is_admin


def test_is_admin_check():
    admin_user = MagicMock()
    admin_user.id = 123456789
    admin_user.username = "anta9onist"
    assert is_admin(admin_user) is True

    regular_user = MagicMock()
    regular_user.id = 99999999
    regular_user.username = "some_reader"
    assert is_admin(regular_user) is False


def test_build_top_selection_keyboard():
    from pulse.bot.keyboards import build_top_selection_keyboard

    # Test default (show_confirm_button=False)
    kbd = build_top_selection_keyboard(issue_date="2026-08-17", total_count=15, selected_indices={2, 4})
    assert len(kbd.inline_keyboard) == 4  # 3 rows of 5 buttons + 1 action row
    row0 = kbd.inline_keyboard[0]
    assert "⬛️ 1" in row0[0].text
    assert "☑️ 2" in row0[1].text
    assert "⬛️ 3" in row0[2].text
    assert "☑️ 4" in row0[3].text

    action_row = kbd.inline_keyboard[-1]
    assert len(action_row) == 1
    assert "🗑 Убрать выбранные (2)" in action_row[0].text
    assert "top_rm:2026-08-17:2,4" in action_row[0].callback_data

    # Test with show_confirm_button=True
    kbd_preview = build_top_selection_keyboard(
        issue_date="2026-08-17",
        total_count=15,
        selected_indices={2, 4},
        show_confirm_button=True,
    )
    action_row_preview = kbd_preview.inline_keyboard[-1]
    assert len(action_row_preview) == 2
    assert "🗑 Убрать выбранные (2)" in action_row_preview[0].text
    assert "confirm_publish_2026-08-17" in action_row_preview[1].callback_data


import pytest
from unittest.mock import AsyncMock, patch
from pulse.bot.handlers.admin import cmd_prompt, get_master_prompt_template, split_long_message


def test_get_master_prompt_template():
    template = get_master_prompt_template()
    assert "{{CURRENT_DATE}}" in template
    assert "{{NEWS}}" in template


def test_split_long_message():
    text = "line1\nline2\nline3\nline4"
    chunks = split_long_message(text, max_chars=12)
    assert len(chunks) > 1
    assert "".join(chunks).replace("\n", "") == "line1line2line3line4"


@pytest.mark.asyncio
async def test_cmd_prompt_generates_txt_file():
    mock_message = AsyncMock()
    mock_message.from_user.id = 123456789
    mock_message.from_user.username = "anta9onist"
    mock_message.text = "/prompt 2026-08-25"

    mock_ranker_instance = MagicMock()
    mock_ranker_instance.get_top_curated_digest.return_value = (
        [],
        [{"headline": f"Тестовая новость {i}"} for i in range(1, 16)],
        [],
    )

    with patch("pulse.bot.handlers.admin.TopicRanker", return_value=mock_ranker_instance), \
         patch("pulse.bot.handlers.admin.get_config") as mock_cfg:
        mock_cfg.return_value.settings.ADMIN_CHAT_ID = 123456789

        await cmd_prompt(mock_message)

        # Verify document was sent
        assert mock_message.answer_document.called
        doc_kwargs = mock_message.answer_document.call_args.kwargs
        assert doc_kwargs["document"].filename == "pulse_prompt_2026-08-25.txt"
        doc_content = doc_kwargs["document"].data.decode("utf-8")
        assert "25 АВГУСТА 2026" in doc_content
        assert "1. Тестовая новость 1" in doc_content
        assert "{{CURRENT_DATE}}" not in doc_content
        assert "{{NEWS}}" not in doc_content

        # Verify text answer was NOT called (no text spam in chat)
        assert not mock_message.answer.called


@pytest.mark.asyncio
async def test_cmd_publish_scheduled_and_cancel():
    from pulse.bot.handlers.admin import cmd_publish_now, SCHEDULED_PUBLISH_TASKS
    SCHEDULED_PUBLISH_TASKS.clear()

    mock_message = AsyncMock()
    mock_message.from_user.id = 123456789
    mock_message.from_user.username = "anta9onist"
    mock_message.chat.id = 123456789
    mock_message.bot = AsyncMock()

    # 1. Test status when empty
    mock_message.text = "/publish status"
    await cmd_publish_now(mock_message)
    mock_message.answer.assert_called_with("ℹ️ Нет запланированных отложенных публикаций.")

    # 2. Test invalid time format
    mock_message.text = "/publish invalid_time"
    await cmd_publish_now(mock_message)
    assert "Неверный формат аргумента" in mock_message.answer.call_args[0][0]

    # 3. Test scheduling with HH:MM format
    mock_message.text = "/publish 23:59"
    with patch("pulse.db.client.get_supabase_client") as mock_db, \
         patch("pulse.bot.handlers.admin.has_valid_cover", return_value=True):
        mock_db.return_value.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
            {"issue_date": "2026-08-25", "image_path": "2026/08/25/cover.webp"}
        ]
        await cmd_publish_now(mock_message)
        assert len(SCHEDULED_PUBLISH_TASKS) == 1
        assert "23:59 МСК" in mock_message.answer.call_args[0][0]

    # 4. Test cancel command
    mock_message.text = "/publish cancel"
    await cmd_publish_now(mock_message)
    assert len(SCHEDULED_PUBLISH_TASKS) == 0
    assert "отменена" in mock_message.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_cmd_help_admin():
    from pulse.bot.handlers.admin import cmd_help

    mock_message = AsyncMock()
    mock_message.from_user.id = 123456789
    mock_message.from_user.username = "anta9onist"

    await cmd_help(mock_message)

    assert mock_message.answer.called
    response_text = mock_message.answer.call_args[0][0]
    assert "СПРАВОЧНИК КОМАНД АДМИНИСТРАТОРА" in response_text
    assert "/publish" in response_text
    assert "/status" in response_text
    assert "/post" in response_text
    assert "/top" in response_text
    assert "/prompt" in response_text
    assert "/reset" in response_text


@pytest.mark.asyncio
async def test_cmd_help_non_admin():
    from pulse.bot.handlers.admin import cmd_help

    mock_message = AsyncMock()
    mock_message.from_user.id = 99999999
    mock_message.from_user.username = "random_reader"

    with patch("pulse.bot.handlers.word.cmd_start", new_callable=AsyncMock) as mock_word_start:
        await cmd_help(mock_message)
        assert mock_word_start.called


def test_create_ipv4_session_forces_af_inet():
    import socket
    from pulse.bot.main import create_ipv4_session

    session = create_ipv4_session()
    assert session._connector_init["family"] == socket.AF_INET
    assert session._connector_init["ttl_dns_cache"] == 300





