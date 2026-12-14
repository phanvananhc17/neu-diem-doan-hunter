"""Gmail IMAP confirmation watcher & Zero-Password Google Calendar (.ics + 1-click link) sync."""

from __future__ import annotations

import email
import hashlib
import imaplib
import logging
import re
import smtplib
from datetime import UTC, datetime, timedelta
from email.header import Header, decode_header
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from neu_hunter.utils.text import VN_TZ, now_vn, strip_vietnamese_accents

logger = logging.getLogger(__name__)

_CONFIRMATION_PHRASES = (
    "xac nhan dang ky",
    "xac nhan tham du",
    "dang ky thanh cong",
    "thu moi tham du",
    "ve tham du",
    "cam on ban da dang ky",
    "hen gap ban tai",
    "forms-receipts-noreply@google.com",
    "ban sao phan hoi cua ban",
    "copy of your responses",
)

_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](20\d{2})(?!\d)")
_SHORT_DATE_RE = re.compile(r"ngay\s+(\d{1,2})[./-](\d{1,2})(?![./-]\d)", re.IGNORECASE)
_TIME_RE = re.compile(r"(?<!\d)(\d{1,2})\s*(?:h|:|gio)\s*(\d{0,2})(?!\d)", re.IGNORECASE)


def _decode_mime_words(raw: str | None) -> str:
    if not raw:
        return ""
    parts: list[str] = []
    for chunk, enc in decode_header(raw):
        if isinstance(chunk, bytes):
            try:
                parts.append(chunk.decode(enc or "utf-8", errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _extract_email_plain_text(msg: email.message.Message) -> str:
    texts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if "attachment" in disp.lower():
                continue
            if ctype == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    texts.append(payload.decode(charset, errors="replace"))
            elif ctype == "text/html" and not texts:
                payload = part.get_payload(decode=True)
                if payload:
                    from bs4 import BeautifulSoup

                    charset = part.get_content_charset() or "utf-8"
                    html_str = payload.decode(charset, errors="replace")
                    texts.append(BeautifulSoup(html_str, "lxml").get_text("\n", strip=True))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            texts.append(payload.decode(charset, errors="replace"))
    return "\n".join(texts).strip()


def parse_event_datetime_window(
    text: str,
    fallback_time_str: str | None = None,
    reference_year: int | None = None,
) -> tuple[datetime, datetime] | None:
    """Extract event (start_dt, end_dt) in GMT+7 from confirmation mail, summary, or event_time."""
    combined = f"{text}\n{fallback_time_str or ''}"
    norm = strip_vietnamese_accents(combined)
    year = reference_year or now_vn().year

    day: int | None = None
    month: int | None = None

    m_full = _DATE_RE.search(combined)
    if m_full:
        day, month, year = int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))
    else:
        m_short = _SHORT_DATE_RE.search(norm)
        if m_short:
            day, month = int(m_short.group(1)), int(m_short.group(2))

    if day is None or month is None:
        return None

    hour, minute = 18, 0
    for tm in _TIME_RE.finditer(norm):
        h = int(tm.group(1))
        m = int(tm.group(2)) if tm.group(2) else 0
        if 6 <= h <= 22 and 0 <= m <= 59:
            hour, minute = h, m
            break

    try:
        start_dt = datetime(year, month, day, hour, minute, tzinfo=VN_TZ)
    except ValueError:
        return None
    end_dt = start_dt + timedelta(hours=2, minutes=30)
    return start_dt, end_dt


def build_google_calendar_quick_url(
    title: str,
    start_dt: datetime,
    end_dt: datetime,
    location: str = "",
    details: str = "",
) -> str:
    """Build a zero-password 1-click Google Calendar event template URL."""
    dates_param = (
        f"{start_dt.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}/"
        f"{end_dt.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    )
    params = {
        "action": "TEMPLATE",
        "text": f"[Điểm Đoàn NEU] {title}",
        "dates": dates_param,
        "location": location or "Đại học Kinh tế Quốc dân (NEU)",
        "details": details[:600],
    }
    return f"https://calendar.google.com/calendar/render?{urlencode(params)}"


def _escape_ics_text(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def build_ics_event_block(
    uid: str,
    title: str,
    start_dt: datetime,
    end_dt: datetime,
    location: str = "",
    description: str = "",
    organizer_email: str = "",
    attendee_email: str = "",
) -> str:
    """Build a single VEVENT block with 2-hour and 30-minute VALARM reminders."""
    dtstamp = now_vn().astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    dtstart = start_dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    dtend = end_dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART:{dtstart}",
        f"DTEND:{dtend}",
        f"SUMMARY:{_escape_ics_text(title)}",
        f"LOCATION:{_escape_ics_text(location or 'Đại học Kinh tế Quốc dân (NEU)')}",
        f"DESCRIPTION:{_escape_ics_text(description)}",
        "STATUS:CONFIRMED",
    ]
    if organizer_email:
        lines.append(f"ORGANIZER;CN=NEU Diem Doan Hunter:mailto:{organizer_email}")
    if attendee_email:
        lines.append(
            f"ATTENDEE;CUTYPE=INDIVIDUAL;ROLE=REQ-PARTICIPANT;PARTSTAT=ACCEPTED;CN={attendee_email}:mailto:{attendee_email}"
        )
    for mins in (120, 30):
        lines.extend(
            [
                "BEGIN:VALARM",
                f"TRIGGER:-PT{mins}M",
                "ACTION:DISPLAY",
                f"DESCRIPTION:Sắp diễn ra sự kiện Điểm Đoàn NEU: {_escape_ics_text(title)}",
                "END:VALARM",
            ]
        )
    lines.append("END:VEVENT")
    return "\r\n".join(lines)


def build_full_ics_calendar(vevent_blocks: list[str], method: str = "PUBLISH") -> str:
    """Wrap one or more VEVENT blocks into a complete RFC-5545 VCALENDAR payload."""
    header = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//NEU Diem Doan Hunter//Confirmed Events//VI",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "X-WR-CALNAME:Sự Kiện Điểm Đoàn NEU (Đã Đăng Ký)",
        "X-WR-TIMEZONE:Asia/Ho_Chi_Minh",
    ]
    return "\r\n".join(header + vevent_blocks + ["END:VCALENDAR", ""])


def does_email_confirm_event(
    email_subject: str,
    email_from: str,
    email_body: str,
    event_title: str,
) -> bool:
    """Return True if an incoming Gmail message is a registration confirmation for event_title."""
    combined_norm = strip_vietnamese_accents(f"{email_subject}\n{email_from}\n{email_body}")
    if not any(phrase in combined_norm for phrase in _CONFIRMATION_PHRASES):
        return False

    norm_title = strip_vietnamese_accents(event_title)
    stopwords = {
        "mo",
        "don",
        "dang",
        "ky",
        "tham",
        "gia",
        "du",
        "su",
        "kien",
        "chuong",
        "trinh",
        "diem",
        "doan",
        "neu",
        "dai",
        "hoc",
        "kinh",
        "te",
        "quoc",
        "dan",
    }
    tokens = [w for w in re.split(r"[^a-z0-9]+", norm_title) if len(w) >= 3 and w not in stopwords]
    if not tokens:
        return "neu" in combined_norm

    matched = sum(1 for tok in tokens if tok in combined_norm)
    required_hits = 1 if len(tokens) <= 2 else 2
    return matched >= required_hits


class GmailCalendarConfirmationSync:
    """Syncs confirmed NEU events to Google Calendar (IMAP mode with password, or Zero-Password .ics feed mode)."""

    def __init__(
        self,
        gmail_user: str,
        gmail_app_password: str,
        ics_output_path: str | Path = "data/neu_diem_doan.ics",
        imap_host: str = "imap.gmail.com",
        smtp_host: str = "smtp.gmail.com",
        smtp_port: int = 465,
    ) -> None:
        self.gmail_user = gmail_user.strip()
        self.gmail_app_password = gmail_app_password.replace(" ", "").strip()
        self.ics_output_path = Path(ics_output_path)
        self.imap_host = imap_host
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port

    def is_configured(self) -> bool:
        return bool(self.gmail_user and self.gmail_app_password)

    def fetch_recent_inbox_messages(self, lookback_days: int = 14, max_messages: int = 40) -> list[dict[str, str]]:
        """Read recent inbox emails via Gmail IMAP SSL (read-only)."""
        since_date = (now_vn() - timedelta(days=lookback_days)).strftime("%d-%b-%Y")
        messages: list[dict[str, str]] = []

        with imaplib.IMAP4_SSL(self.imap_host, 993) as imap:
            imap.login(self.gmail_user, self.gmail_app_password)
            imap.select("INBOX", readonly=True)
            status, data = imap.search(None, f"(SINCE {since_date})")
            if status != "OK" or not data or not data[0]:
                return []

            msg_ids = data[0].split()[-max_messages:]
            for mid in reversed(msg_ids):
                f_status, msg_data = imap.fetch(mid, "(RFC822)")
                if f_status != "OK" or not msg_data:
                    continue
                for response_part in msg_data:
                    if isinstance(response_part, tuple) and len(response_part) >= 2:
                        parsed = email.message_from_bytes(response_part[1])
                        messages.append(
                            {
                                "subject": _decode_mime_words(parsed.get("Subject")),
                                "from": _decode_mime_words(parsed.get("From")),
                                "body": _extract_email_plain_text(parsed),
                            }
                        )
        return messages

    def sync_confirmed_events(self, seen_events: dict[str, dict[str, Any]]) -> int:
        """Sync confirmed events to Google Calendar (IMAP mail verification if password set, else Zero-Password form-confirmed mode)."""
        newly_synced = 0

        if not self.is_configured():
            # ZERO-PASSWORD MODE: Auto-sync events where Google Forms confirmed submission ("registered")
            for _key, meta in seen_events.items():
                if meta.get("calendar_synced") or meta.get("auto_reg_status") != "registered":
                    continue
                window = parse_event_datetime_window(
                    str(meta.get("summary") or ""),
                    fallback_time_str=meta.get("event_time"),
                )
                if not window:
                    continue
                start_dt, end_dt = window
                meta["calendar_synced"] = True
                meta["calendar_synced_at"] = now_vn().isoformat()
                meta["confirmed_start"] = start_dt.isoformat()
                meta["confirmed_end"] = end_dt.isoformat()
                meta["confirmed_location"] = str(meta.get("location") or "Đại học Kinh tế Quốc dân (NEU)")
                newly_synced += 1

            self._write_published_ics(seen_events)
            return newly_synced

        # IMAP MODE: Verify incoming confirmation email in Gmail Inbox before syncing
        pending_keys = [
            k
            for k, meta in seen_events.items()
            if not meta.get("calendar_synced")
            and meta.get("auto_reg_status") in ("registered", None)
            and meta.get("event_title")
        ]
        if not pending_keys:
            self._write_published_ics(seen_events)
            return 0

        try:
            inbox_msgs = self.fetch_recent_inbox_messages()
        except Exception as exc:
            logger.warning("Không thể đọc hộp thư Gmail IMAP để kiểm tra mail xác nhận: %s", exc)
            self._write_published_ics(seen_events)
            return 0

        for key in pending_keys:
            meta = seen_events[key]
            title = str(meta.get("event_title") or "").strip()
            matched_mail = None
            for m in inbox_msgs:
                if does_email_confirm_event(m["subject"], m["from"], m["body"], title):
                    matched_mail = m
                    break

            if not matched_mail:
                continue

            window = parse_event_datetime_window(
                matched_mail["body"],
                fallback_time_str=meta.get("event_time"),
            )
            if not window:
                logger.info("Đã thấy mail xác nhận cho '%s' nhưng chưa trích xuất được ngày giờ cụ thể.", title)
                continue

            start_dt, end_dt = window
            uid = hashlib.sha256(f"neu-hunter-{key}".encode()).hexdigest()[:24] + "@neu-hunter"
            location = str(meta.get("location") or "Đại học Kinh tế Quốc dân (NEU)")
            description = (
                f"✅ Đã xác nhận qua email: {matched_mail['subject']}\n"
                f"🔗 Nguồn sự kiện: {meta.get('source_url') or ''}\n\n"
                f"{matched_mail['body'][:600]}"
            )

            self._send_calendar_invite_email(
                uid=uid,
                title=f"[Điểm Đoàn NEU] {title}",
                start_dt=start_dt,
                end_dt=end_dt,
                location=location,
                description=description,
            )
            meta["calendar_synced"] = True
            meta["calendar_synced_at"] = now_vn().isoformat()
            meta["confirmed_start"] = start_dt.isoformat()
            meta["confirmed_end"] = end_dt.isoformat()
            meta["confirmed_location"] = location
            newly_synced += 1
            logger.info("Đã tự động thêm sự kiện đã xác nhận vào Google Calendar: %s", title)

        self._write_published_ics(seen_events)
        return newly_synced

    def _send_calendar_invite_email(
        self,
        uid: str,
        title: str,
        start_dt: datetime,
        end_dt: datetime,
        location: str,
        description: str,
    ) -> None:
        """Send an RFC-5545 METHOD:REQUEST invite so Google Calendar adds it automatically."""
        vevent = build_ics_event_block(
            uid=uid,
            title=title,
            start_dt=start_dt,
            end_dt=end_dt,
            location=location,
            description=description,
            organizer_email=self.gmail_user,
            attendee_email=self.gmail_user,
        )
        ics_content = build_full_ics_calendar([vevent], method="REQUEST")

        msg = MIMEMultipart("mixed")
        msg["Subject"] = str(Header(f"📅 Đã thêm lịch: {title}", "utf-8"))
        msg["From"] = f"NEU Diem Doan Calendar <{self.gmail_user}>"
        msg["To"] = self.gmail_user

        alt = MIMEMultipart("alternative")
        time_display = start_dt.strftime("%H:%M ngày %d/%m/%Y")
        alt.attach(
            MIMEText(
                f"Đã phát hiện thư xác nhận đăng ký thành công trong Gmail và tự động thêm vào Google Calendar:\n"
                f"- Sự kiện: {title}\n- Thời gian: {time_display}\n- Địa điểm: {location}\n",
                "plain",
                "utf-8",
            )
        )

        cal_part = MIMEBase("text", "calendar", method="REQUEST", name="invite.ics")
        cal_part.set_payload(ics_content.encode("utf-8"))
        email.encoders.encode_base64(cal_part)
        cal_part.add_header("Content-Transfer-Encoding", "base64")
        alt.attach(cal_part)
        msg.attach(alt)

        with smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, timeout=30) as server:
            server.login(self.gmail_user, self.gmail_app_password)
            server.sendmail(self.gmail_user, [self.gmail_user], msg.as_string())

    def _write_published_ics(self, seen_events: dict[str, dict[str, Any]]) -> None:
        """Maintain data/neu_diem_doan.ics containing all confirmed calendar events."""
        blocks: list[str] = []
        for key, meta in sorted(seen_events.items()):
            if not meta.get("calendar_synced") or not meta.get("confirmed_start"):
                continue
            try:
                start_dt = datetime.fromisoformat(str(meta["confirmed_start"]))
                end_dt = datetime.fromisoformat(str(meta["confirmed_end"]))
            except ValueError:
                continue
            uid = hashlib.sha256(f"neu-hunter-{key}".encode()).hexdigest()[:24] + "@neu-hunter"
            blocks.append(
                build_ics_event_block(
                    uid=uid,
                    title=f"[Điểm Đoàn NEU] {meta.get('event_title', 'Sự kiện NEU')}",
                    start_dt=start_dt,
                    end_dt=end_dt,
                    location=str(meta.get("confirmed_location") or "Đại học Kinh tế Quốc dân (NEU)"),
                    description=f"Nguồn: {meta.get('source_url') or ''}",
                )
            )

        self.ics_output_path.parent.mkdir(parents=True, exist_ok=True)
        self.ics_output_path.write_text(build_full_ics_calendar(blocks, method="PUBLISH"), encoding="utf-8")
