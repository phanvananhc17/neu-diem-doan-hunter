"""Zero-secret fallback notifier via GitHub Issues (triggers GitHub email to repo owner)."""

from __future__ import annotations

import logging
from datetime import datetime

import httpx

from neu_hunter.models import DiscoveredEvent
from neu_hunter.notifier.gmail_notifier import SOURCE_LABELS, build_email_subject
from neu_hunter.utils.links import is_safe_http_url
from neu_hunter.utils.text import now_vn

logger = logging.getLogger(__name__)


def render_github_issue_markdown(
    events: list[DiscoveredEvent],
    owner_login: str = "",
    run_time: datetime | None = None,
    is_test: bool = False,
) -> str:
    """Render Markdown issue body with @owner mention and prominent Form registration links."""
    dt = run_time or now_vn()
    time_str = dt.strftime("%H:%M ngày %d/%m/%Y (GMT+7)")
    mention = f"cc @{owner_login.strip()}" if owner_login.strip() else ""

    lines: list[str] = []
    if is_test:
        lines.append(
            "> 🧪 **THÔNG BÁO KIỂM THỬ (ZERO-SECRET MODE):** Bạn nhận được thông báo này qua "
            "email gắn với tài khoản GitHub mà không cần nhập mật khẩu Gmail!"
        )
        lines.append("")

    header_line = f"🎓 **Cập nhật lúc {time_str}** — Phát hiện **{len(events)}** sự kiện mới."
    if mention:
        header_line += f" ({mention})"
    lines.append(header_line)
    lines.append("")
    lines.append("---")

    for idx, ev in enumerate(events, 1):
        a = ev.analysis
        item = ev.item
        badge = "✅ **CHẮC CHẮN CÓ ĐIỂM ĐOÀN**" if a.diem_doan_status == "confirmed" else "⭐ **TIỀM NĂNG CÓ ĐIỂM ĐOÀN**"
        pts = f" • 🏅 `{a.points_info}`" if a.points_info else ""
        source_label = SOURCE_LABELS.get(item.source_type, item.source_type)

        lines.append(f"### {idx}. {a.event_title}")
        lines.append(f"{badge}{pts} *(Độ tin cậy AI: {int(round(a.confidence * 100))}%)*")
        lines.append("")

        if ev.auto_reg_status == "registered":
            field_labels = ", ".join(ev.auto_reg_fields.keys())
            extra = f" *(Đã điền {len(ev.auto_reg_fields)} mục: {field_labels})*" if field_labels else ""
            lines.append(f"- 🎉 **Trạng thái tự đăng ký:** **ĐÃ TỰ ĐỘNG ĐIỀN & GỬI FORM THÀNH CÔNG!**{extra}")
        elif ev.auto_reg_status == "blocked_penalty":
            lines.append(f"- ⛔ **Trạng thái tự đăng ký:** **ĐÃ CHẶN TỰ ĐĂNG KÝ** — {ev.auto_reg_reason}")
        elif ev.auto_reg_status in ("needs_manual", "failed", "blocked_not_confirmed_points") and ev.auto_reg_reason:
            lines.append(f"- ℹ️ **Trạng thái tự đăng ký:** Chưa tự điền ({ev.auto_reg_reason})")

        if a.organizer or item.author:
            lines.append(f"- 🏢 **Đơn vị tổ chức:** {a.organizer or item.author}")
        if a.event_time:
            lines.append(f"- ⏰ **Thời gian:** {a.event_time}")
        if a.registration_deadline:
            lines.append(f"- ⏳ **Hạn đăng ký:** **{a.registration_deadline}**")
        if a.location:
            lines.append(f"- 📍 **Địa điểm:** {a.location}")
        lines.append(f"- 📡 **Nguồn quét:** {item.source_name} ({source_label})")

        if a.summary:
            lines.append("")
            lines.append(f"> {a.summary}")

        lines.append("")
        reg_url = ev.registration_url if is_safe_http_url(ev.registration_url) else None
        src_url = item.url if is_safe_http_url(item.url) else None

        if reg_url:
            cta_text = "📝 XEM LẠI FORM ĐÃ ĐĂNG KÝ →" if ev.auto_reg_status == "registered" else "📝 MỞ FORM ĐĂNG KÝ NGAY →"
            lines.append(f"### 👉 [{cta_text}]({reg_url})")
            if src_url:
                lines.append(f"🔗 [Xem bài viết gốc]({src_url})")
        elif src_url:
            lines.append(f"### 👉 [🔗 MỞ BÀI VIẾT GỐC ĐỂ ĐĂNG KÝ →]({src_url})")
            lines.append("*(Link Form có thể nằm trong mã QR trên ảnh hoặc bình luận bài viết gốc)*")

        from neu_hunter.calendar_sync import (
            build_google_calendar_quick_url,
            parse_event_datetime_window,
        )

        cal_window = parse_event_datetime_window(
            f"{a.summary}\n{item.content[:600]}",
            fallback_time_str=a.event_time,
        )
        if cal_window:
            gcal_url = build_google_calendar_quick_url(
                title=a.event_title,
                start_dt=cal_window[0],
                end_dt=cal_window[1],
                location=a.location or "Đại học Kinh tế Quốc dân (NEU)",
                details=f"Nguồn: {src_url or ''}\nForm: {reg_url or ''}",
            )
            lines.append(f"📅 [Thêm nhanh vào Google Calendar (1 chạm)]({gcal_url})")

        lines.append("")
        lines.append("---")

    lines.append(
        "*🤖 Tự động săn mỗi 3.5 tiếng bởi **NEU Điểm Đoàn Hunter**. "
        "Bạn có thể đóng (Close) Issue này sau khi đã đăng ký xong.*"
    )
    return "\n".join(lines)


class GitHubIssueNotifier:
    """Creates a GitHub Issue mentioning the repo owner so GitHub emails their inbox automatically."""

    def __init__(
        self,
        github_token: str,
        repository: str,
        owner_login: str = "",
        http_client: httpx.Client | None = None,
    ) -> None:
        self.github_token = github_token.strip()
        self.repository = repository.strip()
        self.owner_login = owner_login.strip() or (
            repository.split("/")[0] if "/" in repository else ""
        )
        self._external_client = http_client

    def is_configured(self) -> bool:
        return bool(self.github_token and "/" in self.repository)

    def send_events(
        self,
        events: list[DiscoveredEvent],
        run_time: datetime | None = None,
        is_test: bool = False,
    ) -> str | None:
        """Create a GitHub Issue for newly discovered events and return its HTML URL."""
        if not events:
            return None
        if not self.is_configured():
            raise RuntimeError("Thiếu GITHUB_TOKEN hoặc GITHUB_REPOSITORY cho chế độ thông báo GitHub.")

        dt = run_time or now_vn()
        title = (
            f"[TEST] {build_email_subject(events, run_time=dt)}"
            if is_test
            else build_email_subject(events, run_time=dt)
        )
        body = render_github_issue_markdown(
            events=events,
            owner_login=self.owner_login,
            run_time=dt,
            is_test=is_test,
        )

        url = f"https://api.github.com/repos/{self.repository}/issues"
        headers = {
            "Authorization": f"Bearer {self.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        client = self._external_client or httpx.Client(timeout=20.0)
        should_close = self._external_client is None
        try:
            resp = client.post(url, json={"title": title, "body": body}, headers=headers)
            resp.raise_for_status()
            issue_url = resp.json().get("html_url", "")
            logger.info("Đã tạo thông báo GitHub Issue (tự gửi mail qua GitHub): %s", issue_url)
            return issue_url
        finally:
            if should_close:
                client.close()
