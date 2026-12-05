"""Tests for Gmail HTML email rendering and SMTP delivery."""

from unittest.mock import MagicMock, patch

from neu_hunter.notifier.gmail_notifier import (
    GmailNotifier,
    build_email_subject,
    build_sample_test_event,
    render_html_email,
    render_plain_text_email,
)


def test_render_html_contains_form_cta_button_and_escapes_html():
    event = build_sample_test_event()
    event.analysis.event_title = 'Hội thảo <script>alert("xss")</script> & Điểm Đoàn'

    html_output = render_html_email([event])
    assert "MỞ FORM ĐĂNG KÝ NGAY" in html_output
    assert event.registration_url in html_output
    assert "<script>" not in html_output
    assert "&lt;script&gt;" in html_output

    plain = render_plain_text_email([event])
    assert event.registration_url in plain


def test_render_html_fallback_when_no_registration_url():
    event = build_sample_test_event()
    event.registration_url = None
    event.analysis.registration_url = None

    html_output = render_html_email([event])
    assert "MỞ BÀI VIẾT GỐC ĐỂ ĐĂNG KÝ" in html_output
    assert "QR" in html_output


def test_subject_and_smtp_send_mock():
    event = build_sample_test_event()
    subject = build_email_subject([event])
    assert "[Điểm Đoàn NEU]" in subject
    assert "+5 điểm Đoàn" in subject

    mock_smtp_instance = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp_instance

    with patch("neu_hunter.notifier.gmail_notifier.smtplib.SMTP_SSL", return_value=mock_smtp_cm) as smtp_cls:
        notifier = GmailNotifier(
            gmail_user="sender@gmail.com",
            gmail_app_password="abcd efgh ijkl mnop",
            recipients=["student@gmail.com"],
        )
        notifier.send_events([event])

    smtp_cls.assert_called_once_with("smtp.gmail.com", 465, timeout=30)
    mock_smtp_instance.login.assert_called_once_with("sender@gmail.com", "abcdefghijklmnop")
    mock_smtp_instance.sendmail.assert_called_once()
