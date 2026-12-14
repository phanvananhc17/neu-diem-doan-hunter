"""Unit tests for Gmail confirmation watcher -> Google Calendar (.ics + invite) sync."""

from unittest.mock import MagicMock, patch

from neu_hunter.calendar_sync import (
    GmailCalendarConfirmationSync,
    does_email_confirm_event,
    parse_event_datetime_window,
)
from neu_hunter.utils.links import score_registration_link


def test_internal_neu_article_never_scored_as_registration_form():
    scored = score_registration_link(
        "https://phongctctqlsv.neu.edu.vn/vi/thong-bao-0835/mo-don-dang-ky-lop-hoc-ky-nang",
        context_text="Mở đơn đăng ký tham gia",
    )
    assert scored.score == 0
    assert scored.reason == "internal_neu_article"


def test_does_email_confirm_event_and_parse_window():
    title = "MỞ ĐƠN ĐĂNG KÝ THAM DỰ ĐẠI NHẠC HỘI BSNEU MUSIC FESTIVAL 2026: NEVELUDE"
    assert (
        does_email_confirm_event(
            email_subject="[BSNEU] Xác nhận đăng ký tham dự BSNEU Music Festival 2026: NEVELUDE",
            email_from="bsneu@neu.edu.vn",
            email_body="Cảm ơn bạn đã đăng ký! Hẹn gặp bạn lúc 13h30 ngày 12/12/2026 tại Hội trường A2.",
            event_title=title,
        )
        is True
    )
    # Unrelated newsletter must NOT trigger confirmation
    assert (
        does_email_confirm_event(
            email_subject="Thông báo lịch thi học kỳ",
            email_from="daotao@neu.edu.vn",
            email_body="Sinh viên xem lịch thi trên cổng thông tin.",
            event_title=title,
        )
        is False
    )

    window = parse_event_datetime_window("Thời gian: 13h30, Thứ Bảy, ngày 12/12/2026")
    assert window is not None
    start_dt, end_dt = window
    assert (start_dt.year, start_dt.month, start_dt.day, start_dt.hour, start_dt.minute) == (
        2026,
        12,
        12,
        13,
        30,
    )
    assert end_dt > start_dt


def test_sync_confirmed_events_waits_for_confirmation_mail_then_creates_calendar_invite(tmp_path):
    ics_file = tmp_path / "neu_diem_doan.ics"
    sync = GmailCalendarConfirmationSync(
        gmail_user="phanmailinh2007@gmail.com",
        gmail_app_password="abcd efgh ijkl mnop",
        ics_output_path=ics_file,
    )

    seen_events = {
        "evt_1": {
            "event_title": "Talkshow FinTech & AI NEU 2026",
            "auto_reg_status": "registered",
            "source_url": "https://youth.neu.edu.vn/talkshow-fintech",
            "location": "Hội trường A2 NEU",
        }
    }

    # Case 1: Inbox has NO confirmation email yet -> do NOT add to Google Calendar
    with patch.object(sync, "fetch_recent_inbox_messages", return_value=[]):
        count = sync.sync_confirmed_events(seen_events)
        assert count == 0
        assert not seen_events["evt_1"].get("calendar_synced")

    # Case 2: Confirmation email arrives -> sends Calendar Invite + writes VEVENT to .ics
    fake_inbox = [
        {
            "subject": "Thư mời tham dự & Xác nhận đăng ký Talkshow FinTech & AI NEU 2026",
            "from": "doanthanhnien@neu.edu.vn",
            "body": "Chúc mừng Phan Thị Mai Linh đã đăng ký thành công! Sự kiện diễn ra lúc 18h00 ngày 20/12/2026 tại Hội trường A2.",
        }
    ]
    mock_smtp_instance = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp_instance

    with (
        patch.object(sync, "fetch_recent_inbox_messages", return_value=fake_inbox),
        patch("neu_hunter.calendar_sync.smtplib.SMTP_SSL", return_value=mock_smtp_cm),
    ):
        count2 = sync.sync_confirmed_events(seen_events)

    assert count2 == 1
    assert seen_events["evt_1"]["calendar_synced"] is True
    mock_smtp_instance.sendmail.assert_called_once()
    ics_text = ics_file.read_text(encoding="utf-8")
    assert "BEGIN:VEVENT" in ics_text
    assert "Talkshow FinTech & AI NEU 2026" in ics_text
    assert "TRIGGER:-PT120M" in ics_text
    assert "TRIGGER:-PT30M" in ics_text
