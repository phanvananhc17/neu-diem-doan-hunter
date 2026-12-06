"""Responsive Gmail HTML email builder and SMTP notifier with registration Form CTA buttons."""

from __future__ import annotations

import html
import logging
import smtplib
from datetime import datetime
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from neu_hunter.models import DiscoveredEvent, EventAnalysis, RawItem
from neu_hunter.utils.links import is_safe_http_url
from neu_hunter.utils.text import now_vn

logger = logging.getLogger(__name__)

SOURCE_LABELS = {
    "facebook_page": "Fanpage Facebook",
    "facebook_search": "Tìm kiếm Facebook",
    "neu_rss": "RSS Website NEU",
    "neu_web": "Website Khoa/Viện NEU",
}


def build_email_subject(events: list[DiscoveredEvent], run_time: datetime | None = None) -> str:
    """Create a punchy, scannable Gmail subject line."""
    dt = run_time or now_vn()
    time_tag = dt.strftime("%H:%M %d/%m")
    if len(events) == 1:
        ev = events[0]
        points = f" ({ev.analysis.points_info})" if ev.analysis.points_info else ""
        prefix = "🔥" if ev.analysis.diem_doan_status == "confirmed" else "📣"
        title = ev.analysis.event_title.strip()[:80]
        return f"[Điểm Đoàn NEU] {prefix} {title}{points}"

    confirmed_count = sum(1 for e in events if e.analysis.diem_doan_status == "confirmed")
    if confirmed_count:
        return (
            f"[Điểm Đoàn NEU] 🔥 {len(events)} sự kiện mới "
            f"({confirmed_count} chắc chắn có điểm) • {time_tag}"
        )
    return f"[Điểm Đoàn NEU] 📣 {len(events)} sự kiện tiềm năng mới • {time_tag}"


def render_html_email(
    events: list[DiscoveredEvent],
    run_time: datetime | None = None,
    is_test: bool = False,
) -> str:
    """Render a mobile-friendly HTML email with prominent Form registration buttons."""
    dt = run_time or now_vn()
    time_str = dt.strftime("%H:%M ngày %d/%m/%Y (GMT+7)")
    confirmed_count = sum(1 for e in events if e.analysis.diem_doan_status == "confirmed")
    likely_count = len(events) - confirmed_count

    cards_html = "\n".join(_render_event_card(ev, idx + 1) for idx, ev in enumerate(events))
    test_banner = (
        '<div style="background:#FEF3C7;border:1px solid #F59E0B;color:#92400E;'
        'padding:10px 14px;border-radius:8px;margin-bottom:16px;font-size:13px;">'
        "<strong>🧪 EMAIL KIỂM THỬ (TEST):</strong> Đây là email mẫu để xác nhận kết nối Gmail SMTP "
        "và nút mở Form đăng ký hoạt động bình thường.</div>"
        if is_test
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>NEU Điểm Đoàn Hunter</title>
</head>
<body style="margin:0;padding:0;background-color:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0F172A;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#F1F5F9;padding:20px 10px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:660px;background-color:#FFFFFF;border-radius:14px;overflow:hidden;box-shadow:0 4px 18px rgba(15,23,42,0.08);">
          <!-- Header -->
          <tr>
            <td style="background:linear-gradient(135deg,#0B3D91 0%,#1D4ED8 100%);padding:24px 24px 20px 24px;color:#FFFFFF;">
              <div style="font-size:12px;letter-spacing:0.8px;text-transform:uppercase;opacity:0.85;font-weight:600;">
                🎓 ĐẠI HỌC KINH TẾ QUỐC DÂN • TỰ ĐỘNG QUÉT MỖI 3.5 TIẾNG
              </div>
              <h1 style="margin:6px 0 6px 0;font-size:22px;line-height:1.3;color:#FFFFFF;">
                Săn Sự Kiện Điểm Đoàn NEU
              </h1>
              <div style="font-size:13px;color:#DBEAFE;">
                Cập nhật lúc {html.escape(time_str)} &nbsp;|&nbsp;
                <strong>{len(events)}</strong> sự kiện mới
                ({confirmed_count} chắc chắn • {likely_count} tiềm năng)
              </div>
            </td>
          </tr>

          <!-- Body -->
          <tr>
            <td style="padding:22px 20px 8px 20px;">
              {test_banner}
              {cards_html}
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td style="padding:16px 24px 22px 24px;background-color:#F8FAFC;border-top:1px solid #E2E8F0;font-size:12px;color:#64748B;line-height:1.6;">
              <div>
                🤖 Được gửi tự động bởi <strong>NEU Điểm Đoàn Hunter</strong>
                (Apify Facebook + RSS/Website các Khoa/Viện NEU + Gemini AI).
              </div>
              <div style="margin-top:4px;">
                💡 Mẹo: Kiểm tra lại thời hạn đăng ký và điều kiện check-in tại bài viết gốc trước khi tham gia để đảm bảo được cộng điểm Đoàn.
              </div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _render_event_card(event: DiscoveredEvent, index: int) -> str:
    a = event.analysis
    item = event.item
    is_confirmed = a.diem_doan_status == "confirmed"

    badge_bg = "#DCFCE7" if is_confirmed else "#DBEAFE"
    badge_fg = "#166534" if is_confirmed else "#1E40AF"
    badge_text = "✅ CHẮC CHẮN CÓ ĐIỂM ĐOÀN" if is_confirmed else "⭐ TIỀM NĂNG CÓ ĐIỂM ĐOÀN"

    points_pill = ""
    if a.points_info:
        points_pill = (
            f'<span style="display:inline-block;background:#FEF3C7;color:#92400E;'
            f'font-size:12px;font-weight:700;padding:4px 10px;border-radius:999px;margin-left:6px;">'
            f"🏅 {html.escape(a.points_info)}</span>"
        )

    source_badge = SOURCE_LABELS.get(item.source_type, item.source_type)
    organizer = a.organizer or item.author or item.source_name

    meta_rows: list[str] = []
    if organizer:
        meta_rows.append(_meta_row("🏢 Đơn vị tổ chức", organizer))
    if a.event_time:
        meta_rows.append(_meta_row("⏰ Thời gian", a.event_time))
    if a.registration_deadline:
        meta_rows.append(_meta_row("⏳ Hạn đăng ký", a.registration_deadline, highlight=True))
    if a.location:
        meta_rows.append(_meta_row("📍 Địa điểm", a.location))
    meta_rows.append(_meta_row("📡 Nguồn quét", f"{item.source_name} ({source_badge})"))

    reg_url = event.registration_url if is_safe_http_url(event.registration_url) else None
    source_url = item.url if is_safe_http_url(item.url) else None

    buttons_html = _render_cta_buttons(reg_url=reg_url, source_url=source_url)
    qr_hint = ""
    if not reg_url:
        qr_hint = (
            '<div style="margin-top:8px;font-size:12px;color:#64748B;">'
            "💡 Link Form không xuất hiện dạng văn bản — có thể nằm trong ảnh QR hoặc bình luận bài viết gốc."
            "</div>"
        )

    summary_html = (
        f'<p style="margin:12px 0 14px 0;font-size:14px;line-height:1.55;color:#334155;">'
        f"{html.escape(a.summary)}</p>"
        if a.summary
        else ""
    )

    autoreg_html = _render_autoreg_banner(event)
    confidence_pct = int(round(a.confidence * 100))

    return f"""
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:18px;border:1px solid #E2E8F0;border-radius:12px;overflow:hidden;background:#FFFFFF;">
  <tr>
    <td style="padding:18px 18px 16px 18px;">
      <div style="margin-bottom:10px;">
        <span style="display:inline-block;background:{badge_bg};color:{badge_fg};font-size:11px;font-weight:700;padding:4px 10px;border-radius:999px;letter-spacing:0.3px;">
          {badge_text}
        </span>
        {points_pill}
        <span style="float:right;font-size:11px;color:#94A3B8;font-weight:600;">
          #{index} • AI {confidence_pct}%
        </span>
      </div>

      <h2 style="margin:0 0 10px 0;font-size:17px;line-height:1.35;color:#0F172A;">
        {html.escape(a.event_title)}
      </h2>

      {autoreg_html}

      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#F8FAFC;border-radius:8px;padding:10px 12px;font-size:13px;">
        {''.join(meta_rows)}
      </table>

      {summary_html}

      <div style="margin-top:14px;">
        {buttons_html}
        {qr_hint}
      </div>
    </td>
  </tr>
</table>"""


def _render_autoreg_banner(event: DiscoveredEvent) -> str:
    st = event.auto_reg_status
    if st == "registered":
        field_names = ", ".join(event.auto_reg_fields.keys())
        detail = f" (Đã điền {len(event.auto_reg_fields)} mục: {field_names})" if field_names else ""
        return (
            '<div style="background:#DCFCE7;border:1px solid #22C55E;color:#14532D;'
            'padding:10px 12px;border-radius:8px;margin-bottom:12px;font-size:13px;">'
            f"<strong>🎉 ĐÃ TỰ ĐỘNG ĐĂNG KÝ THÀNH CÔNG CHO BẠN!</strong>{html.escape(detail)}"
            "</div>"
        )
    if st == "blocked_penalty":
        return (
            '<div style="background:#FEE2E2;border:1px solid #EF4444;color:#7F1D1D;'
            'padding:10px 12px;border-radius:8px;margin-bottom:12px;font-size:13px;">'
            f"<strong>⛔ KHÔNG TỰ ĐĂNG KÝ (CÓ ĐIỂM PHẠT / THU PHÍ):</strong> {html.escape(event.auto_reg_reason)}"
            "</div>"
        )
    if st in ("needs_manual", "failed", "blocked_not_confirmed_points") and event.auto_reg_reason:
        return (
            '<div style="background:#FEF3C7;border:1px solid #F59E0B;color:#78350F;'
            'padding:10px 12px;border-radius:8px;margin-bottom:12px;font-size:13px;">'
            f"<strong>ℹ️ Chưa tự điền Form:</strong> {html.escape(event.auto_reg_reason)}"
            "</div>"
        )
    return ""


def _meta_row(label: str, value: str, highlight: bool = False) -> str:
    val_style = "color:#B91C1C;font-weight:700;" if highlight else "color:#1E293B;"
    return (
        f'<tr>'
        f'<td style="padding:3px 8px 3px 0;color:#64748B;white-space:nowrap;vertical-align:top;width:130px;">'
        f"{html.escape(label)}:</td>"
        f'<td style="padding:3px 0;{val_style}vertical-align:top;">'
        f"{html.escape(value)}</td>"
        f"</tr>"
    )


def _render_cta_buttons(reg_url: str | None, source_url: str | None) -> str:
    parts: list[str] = []
    if reg_url:
        safe_reg = html.escape(reg_url, quote=True)
        parts.append(
            f'<a href="{safe_reg}" target="_blank" rel="noopener noreferrer" '
            f'style="display:inline-block;background:#16A34A;color:#FFFFFF;text-decoration:none;'
            f'font-weight:700;font-size:14px;padding:11px 20px;border-radius:8px;margin-right:10px;margin-bottom:6px;">'
            f"📝 MỞ FORM ĐĂNG KÝ NGAY →</a>"
        )
        if source_url:
            safe_src = html.escape(source_url, quote=True)
            parts.append(
                f'<a href="{safe_src}" target="_blank" rel="noopener noreferrer" '
                f'style="display:inline-block;background:#EFF6FF;color:#1D4ED8;border:1px solid #BFDBFE;'
                f'text-decoration:none;font-weight:600;font-size:13px;padding:10px 16px;border-radius:8px;margin-bottom:6px;">'
                f"🔗 Xem bài viết gốc</a>"
            )
    elif source_url:
        safe_src = html.escape(source_url, quote=True)
        parts.append(
            f'<a href="{safe_src}" target="_blank" rel="noopener noreferrer" '
            f'style="display:inline-block;background:#1D4ED8;color:#FFFFFF;text-decoration:none;'
            f'font-weight:700;font-size:14px;padding:11px 20px;border-radius:8px;margin-bottom:6px;">'
            f"🔗 MỞ BÀI VIẾT GỐC ĐỂ ĐĂNG KÝ →</a>"
        )
    return "".join(parts)


def render_plain_text_email(
    events: list[DiscoveredEvent],
    run_time: datetime | None = None,
) -> str:
    """Render clean plain-text fallback for email clients that block HTML."""
    dt = run_time or now_vn()
    lines = [
        f"NEU ĐIỂM ĐOÀN HUNTER — Cập nhật lúc {dt.strftime('%H:%M %d/%m/%Y (GMT+7)')}",
        f"Phát hiện {len(events)} sự kiện mới:",
        "=" * 60,
    ]
    for idx, ev in enumerate(events, 1):
        a = ev.analysis
        status_label = "CHẮC CHẮN CÓ ĐIỂM ĐOÀN" if a.diem_doan_status == "confirmed" else "TIỀM NĂNG"
        lines.append(f"\n[{idx}] {a.event_title} ({status_label})")
        if a.points_info:
            lines.append(f"  - Điểm Đoàn: {a.points_info}")
        if a.organizer:
            lines.append(f"  - Đơn vị: {a.organizer}")
        if a.event_time:
            lines.append(f"  - Thời gian: {a.event_time}")
        if a.registration_deadline:
            lines.append(f"  - Hạn đăng ký: {a.registration_deadline}")
        if a.location:
            lines.append(f"  - Địa điểm: {a.location}")
        if a.summary:
            lines.append(f"  - Tóm tắt: {a.summary}")
        if ev.registration_url:
            lines.append(f"  - MỞ FORM ĐĂNG KÝ: {ev.registration_url}")
        lines.append(f"  - Bài viết gốc: {ev.item.url}")
    return "\n".join(lines)


def build_sample_test_event() -> DiscoveredEvent:
    """Build a realistic mock NEU event for `neu-hunter test-email`."""
    now = now_vn()
    item = RawItem(
        source_type="facebook_page",
        source_name="Đoàn Thanh niên Đại học Kinh tế Quốc dân",
        url="https://www.facebook.com/YouthNEU/",
        title="[TEST] Hội thảo Kỹ năng Phân tích Dữ liệu & AI cho Sinh viên NEU",
        content="Sự kiện mẫu kiểm thử hệ thống gửi email NEU Điểm Đoàn Hunter.",
        author="Đoàn Thanh niên NEU",
        published_at=now,
        extracted_links=["https://docs.google.com/forms/d/e/1FAIpQLSe_NEU_TEST_FORM/viewform"],
        priority="high",
    )
    analysis = EventAnalysis(
        is_neu_diem_doan_event=True,
        diem_doan_status="confirmed",
        confidence=0.98,
        event_title="[TEST] Talkshow: Săn Điểm Đoàn & Kỹ năng Công nghệ cùng NEU Youth",
        organizer="Đoàn Thanh niên Đại học Kinh tế Quốc dân",
        points_info="+5 điểm Đoàn",
        event_time="18h00 Thứ Năm tuần này",
        registration_deadline="23h59 trước ngày diễn ra sự kiện",
        location="Hội trường A2, Đại học Kinh tế Quốc dân",
        registration_url="https://docs.google.com/forms/d/e/1FAIpQLSe_NEU_TEST_FORM/viewform",
        summary=(
            "Đây là sự kiện mẫu dùng để kiểm tra định dạng email HTML, kết nối Gmail App Password "
            "và nút mở Form đăng ký nhanh của bộ công cụ NEU Điểm Đoàn Hunter."
        ),
        reason="Email kiểm thử hệ thống.",
    )
    return DiscoveredEvent(
        event_key="test_event_preview",
        item=item,
        analysis=analysis,
        registration_url=analysis.registration_url,
        discovered_at=now,
    )


class GmailNotifier:
    """Sends rich HTML alert emails via Gmail SMTP over SSL."""

    def __init__(
        self,
        gmail_user: str,
        gmail_app_password: str,
        recipients: list[str],
        smtp_host: str = "smtp.gmail.com",
        smtp_port: int = 465,
    ) -> None:
        self.gmail_user = gmail_user.strip()
        # Strip spaces often copied from Google's 4x4 App Password display
        self.gmail_app_password = gmail_app_password.replace(" ", "").strip()
        self.recipients = [r.strip() for r in recipients if r.strip()]
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port

    def send_events(
        self,
        events: list[DiscoveredEvent],
        run_time: datetime | None = None,
        is_test: bool = False,
    ) -> None:
        """Send an HTML + plain-text email containing all newly discovered NEU events."""
        if not events:
            logger.info("Không có sự kiện mới — không gửi email.")
            return
        if not self.gmail_user or not self.gmail_app_password:
            raise RuntimeError("Thiếu GMAIL_USER hoặc GMAIL_APP_PASSWORD để gửi thông báo Gmail.")
        if not self.recipients:
            raise RuntimeError("Danh sách email người nhận (GMAIL_RECIPIENTS / GMAIL_USER) đang trống.")

        dt = run_time or now_vn()
        subject = (
            f"[TEST] {build_email_subject(events, run_time=dt)}"
            if is_test
            else build_email_subject(events, run_time=dt)
        )
        html_body = render_html_email(events, run_time=dt, is_test=is_test)
        text_body = render_plain_text_email(events, run_time=dt)

        msg = MIMEMultipart("alternative")
        msg["Subject"] = str(Header(subject, "utf-8"))
        msg["From"] = f"NEU Diem Doan Hunter <{self.gmail_user}>"
        msg["To"] = ", ".join(self.recipients)

        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        logger.info("Đang gửi email thông báo (%d sự kiện) tới %s...", len(events), ", ".join(self.recipients))
        with smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, timeout=30) as server:
            server.login(self.gmail_user, self.gmail_app_password)
            server.sendmail(self.gmail_user, self.recipients, msg.as_string())
        logger.info("Đã gửi thông báo Gmail thành công!")
