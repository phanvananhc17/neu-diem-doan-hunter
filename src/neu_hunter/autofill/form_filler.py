"""Google Forms parser, double-shield penalty inspector, and automated submitter."""

from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from neu_hunter.autofill.field_mapper import FormQuestion, match_question_answer
from neu_hunter.autofill.profile import (
    AutoRegistrationResult,
    StudentProfile,
    detect_penalty_or_fee_risk,
    text_confirms_diem_doan,
)
from neu_hunter.models import DiscoveredEvent

logger = logging.getLogger(__name__)

_FB_LOAD_DATA_RE = re.compile(r"FB_PUBLIC_LOAD_DATA_\s*=\s*(\[.+?\]);\s*</script>", re.DOTALL)

# Google Forms internal type codes in FB_PUBLIC_LOAD_DATA_
_GF_TYPE_MAP = {
    0: "text",
    1: "paragraph",
    2: "radio",
    3: "dropdown",
    4: "checkbox",
    7: "grid",
    8: "page_break",
    9: "date",
    10: "time",
    13: "file",
}


class ParsedGoogleForm:
    """Structured representation of a public Google Form extracted from FB_PUBLIC_LOAD_DATA_."""

    def __init__(
        self,
        view_url: str,
        action_url: str,
        title: str,
        description: str,
        questions: list[FormQuestion],
        page_count: int,
        fbzx: str,
        collects_email_input: bool,
        requires_login: bool,
    ) -> None:
        self.view_url = view_url
        self.action_url = action_url
        self.title = title
        self.description = description
        self.questions = questions
        self.page_count = page_count
        self.fbzx = fbzx
        self.collects_email_input = collects_email_input
        self.requires_login = requires_login

    def full_text_for_safety_scan(self) -> str:
        parts = [self.title, self.description]
        for q in self.questions:
            parts.append(q.title)
            if q.description:
                parts.append(q.description)
            parts.extend(q.options)
        return "\n".join(p for p in parts if p)


def parse_google_form_html(html: str, final_url: str) -> ParsedGoogleForm | None:
    """Parse a Google Form HTML page into questions, metadata, and hidden submission tokens."""
    match = _FB_LOAD_DATA_RE.search(html)
    if not match:
        return None

    try:
        raw_data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None

    form_meta = raw_data[1] if len(raw_data) > 1 and isinstance(raw_data[1], list) else []
    description = str(form_meta[0] or "") if len(form_meta) > 0 else ""
    title = str(raw_data[3] or "") if len(raw_data) > 3 else ""
    if not title and len(form_meta) > 8 and form_meta[8]:
        title = str(form_meta[8])

    raw_items = form_meta[1] if len(form_meta) > 1 and isinstance(form_meta[1], list) else []
    questions: list[FormQuestion] = []
    page_breaks = 0

    for item in raw_items:
        if not isinstance(item, list) or len(item) < 4:
            continue
        q_id = str(item[0])
        q_title = str(item[1] or "").strip()
        q_desc = str(item[2] or "").strip()
        q_type_code = item[3]

        if q_type_code == 8:
            page_breaks += 1
            # Still include section title/description text for safety scanning via non-required banner
            continue
        if q_type_code == 6:
            # Informational text card
            continue

        field_type = _GF_TYPE_MAP.get(q_type_code, "unknown")
        input_specs = item[4] if len(item) > 4 and isinstance(item[4], list) else []
        if not input_specs:
            if field_type == "file":
                questions.append(
                    FormQuestion(
                        question_id=q_id,
                        entry_id="",
                        title=q_title,
                        description=q_desc,
                        field_type="file",
                        required=True,
                    )
                )
            continue

        first_spec = input_specs[0]
        if not isinstance(first_spec, list) or len(first_spec) < 3:
            continue

        entry_id = f"entry.{first_spec[0]}"
        raw_opts = first_spec[1] if isinstance(first_spec[1], list) else []
        required = bool(first_spec[2] == 1)

        options: list[str] = []
        for opt in raw_opts:
            if isinstance(opt, list) and len(opt) > 0 and opt[0] is not None:
                opt_val = str(opt[0]).strip()
                if opt_val:
                    options.append(opt_val)

        # Grid questions have multiple sub-entries; treat required grids as complex/manual
        if len(input_specs) > 1 or field_type in ("grid", "unknown"):
            field_type = "unknown"

        questions.append(
            FormQuestion(
                question_id=q_id,
                entry_id=entry_id,
                title=q_title,
                description=q_desc,
                field_type=field_type,
                required=required,
                options=options,
            )
        )

    soup = BeautifulSoup(html, "lxml")
    form_tag = soup.find("form")
    action_url = (
        str(form_tag.get("action"))
        if form_tag and form_tag.get("action")
        else re.sub(r"/viewform.*$", "/formResponse", final_url)
    )
    fbzx_input = soup.find("input", attrs={"name": "fbzx"})
    fbzx = str(fbzx_input.get("value") or "") if fbzx_input else ""
    email_input = soup.find("input", attrs={"name": "emailAddress"})

    # Detect if Google Form requires verified Google login (not fillable anonymously)
    requires_login = "accounts.google.com" in final_url or (
        form_tag is None and "freebirdFormviewerViewFormContent" not in html
    )

    return ParsedGoogleForm(
        view_url=final_url,
        action_url=action_url,
        title=title,
        description=description,
        questions=questions,
        page_count=1 + page_breaks,
        fbzx=fbzx,
        collects_email_input=email_input is not None,
        requires_login=requires_login,
    )


class EventAutoRegistrar:
    """Safely inspects and auto-submits NEU event forms when Điểm Đoàn is present and NO penalty exists."""

    def __init__(
        self,
        profile: StudentProfile | None,
        enabled: bool = True,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.profile = profile
        self.enabled = enabled
        self._external_client = http_client

    def is_ready(self) -> bool:
        return bool(self.enabled and self.profile and self.profile.is_complete_for_autofill())

    def try_register(self, event: DiscoveredEvent, dry_run: bool = False) -> AutoRegistrationResult:
        """Inspect post + form for penalties, verify Điểm Đoàn, map fields, and submit."""
        if not self.is_ready() or self.profile is None:
            return AutoRegistrationResult(status="disabled", reason="Chưa cấu hình hồ sơ sinh viên tự điền.")

        if not event.registration_url:
            return AutoRegistrationResult(status="no_form", reason="Bài viết không có link Form trực tiếp.")

        # Shield 0: AI-detected penalty/fee risk
        if event.analysis.has_penalty_risk:
            return AutoRegistrationResult(
                status="blocked_penalty",
                reason=f"AI phát hiện quy định điểm phạt/phí: {event.analysis.penalty_note or 'Có rủi ro bị phạt khi vắng'}",
            )

        # Shield 1: Check post title + content + AI summary for penalty / fee risks
        post_blob = "\n".join(
            p
            for p in (
                event.item.title,
                event.item.content,
                event.analysis.summary,
                event.analysis.reason,
                event.analysis.points_info or "",
            )
            if p
        )
        post_penalty = detect_penalty_or_fee_risk(post_blob)
        if post_penalty:
            return AutoRegistrationResult(
                status="blocked_penalty",
                reason=f"Phát hiện rủi ro trong bài đăng: {post_penalty}",
            )

        client = self._external_client or httpx.Client(
            follow_redirects=True,
            timeout=httpx.Timeout(25.0, connect=10.0),
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8",
            },
        )
        should_close = self._external_client is None

        try:
            resp = client.get(event.registration_url)
            final_url = str(resp.url)
            host = urlparse(final_url).netloc.lower()

            # Check login walls or CAPTCHA gates (never bypass per strict safety rules)
            if any(
                login_host in host
                for login_host in ("accounts.google.com", "login.microsoftonline.com", "login.live.com")
            ):
                return AutoRegistrationResult(
                    status="needs_manual",
                    reason="Form yêu cầu đăng nhập tài khoản Google/Microsoft của bạn.",
                    final_form_url=final_url,
                )

            lower_html = resp.text.lower()
            if any(
                closed in lower_html
                for closed in (
                    "no longer accepting responses",
                    "không còn chấp nhận phản hồi",
                    "biểu mẫu này đã đóng",
                )
            ):
                return AutoRegistrationResult(
                    status="needs_manual",
                    reason="Form đăng ký đã đóng nhận phản hồi.",
                    final_form_url=final_url,
                )

            if "docs.google.com/forms" not in final_url:
                return AutoRegistrationResult(
                    status="needs_manual",
                    reason=f"Biểu mẫu ngoài Google Forms ({host}) — bấm mở link để kiểm tra và điền.",
                    final_form_url=final_url,
                )

            parsed = parse_google_form_html(resp.text, final_url)
            if parsed is None or parsed.requires_login:
                return AutoRegistrationResult(
                    status="needs_manual",
                    reason="Form yêu cầu đăng nhập tài khoản Google hoặc xác thực bổ sung.",
                    final_form_url=final_url,
                )

            # Shield 2: Check full Form text (description + all questions + options) for penalties!
            form_text = parsed.full_text_for_safety_scan()
            form_penalty = detect_penalty_or_fee_risk(form_text)
            if form_penalty:
                return AutoRegistrationResult(
                    status="blocked_penalty",
                    reason=f"Phát hiện quy định phạt/phí ngay trong Form: {form_penalty}",
                    final_form_url=final_url,
                )

            # Verify Điểm Đoàn is genuinely confirmed in either the post OR inside the Form itself
            form_has_points = text_confirms_diem_doan(form_text)
            post_has_points = (
                event.analysis.diem_doan_status == "confirmed" or text_confirms_diem_doan(post_blob)
            )
            if not (post_has_points or form_has_points):
                return AutoRegistrationResult(
                    status="blocked_not_confirmed_points",
                    reason="Chưa ghi rõ cộng Điểm Đoàn trong bài viết hoặc trong Form — để bạn tự chọn.",
                    final_form_url=final_url,
                )

            if form_has_points and event.analysis.diem_doan_status != "confirmed":
                event.analysis.diem_doan_status = "confirmed"
                if not event.analysis.points_info:
                    event.analysis.points_info = "Có Điểm Đoàn (xác nhận trong Form)"

            # Map all questions
            form_payload: list[tuple[str, str]] = []
            submitted_summary: dict[str, str] = {}

            if parsed.collects_email_input:
                email_val = self.profile.effective_personal_email()
                form_payload.append(("emailAddress", email_val))
                submitted_summary["Email nhận phản hồi"] = email_val

            for q in parsed.questions:
                if not q.entry_id and q.required:
                    return AutoRegistrationResult(
                        status="needs_manual",
                        reason=f"Form yêu cầu câu hỏi đặc biệt/tải tệp: '{q.title}'",
                        final_form_url=final_url,
                        form_confirmed_points=form_has_points,
                    )

                answer = match_question_answer(q, self.profile)
                if answer is None or answer == "" or answer == []:
                    if q.required:
                        return AutoRegistrationResult(
                            status="needs_manual",
                            reason=f"Có câu hỏi bắt buộc cần bạn tự chọn: '{q.title}'",
                            final_form_url=final_url,
                            form_confirmed_points=form_has_points,
                        )
                    continue

                if isinstance(answer, list):
                    for item_val in answer:
                        form_payload.append((q.entry_id, item_val))
                    submitted_summary[q.title] = ", ".join(answer)
                else:
                    form_payload.append((q.entry_id, answer))
                    submitted_summary[q.title] = answer

            if not submitted_summary:
                return AutoRegistrationResult(
                    status="needs_manual",
                    reason="Không tìm thấy trường thông tin sinh viên tiêu chuẩn để điền.",
                    final_form_url=final_url,
                )

            if dry_run:
                return AutoRegistrationResult(
                    status="registered",
                    reason="[DRY-RUN] Đã khớp đầy đủ trường Form (chưa bấm Gửi thật).",
                    submitted_fields=submitted_summary,
                    final_form_url=final_url,
                    form_confirmed_points=form_has_points,
                )

            # Include Google Forms multi-page history ("0" or "0,1,...") and tokens
            page_history = ",".join(str(i) for i in range(parsed.page_count))
            form_payload.append(("fvv", "1"))
            form_payload.append(("pageHistory", page_history))
            if parsed.fbzx:
                form_payload.append(("fbzx", parsed.fbzx))
                form_payload.append(("partialResponse", f'[null,null,"{parsed.fbzx}"]'))

            from urllib.parse import urlencode

            encoded_body = urlencode(form_payload, doseq=True)
            submit_resp = client.post(
                parsed.action_url,
                content=encoded_body,
                headers={
                    "Origin": "https://docs.google.com",
                    "Referer": parsed.view_url,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )

            if submit_resp.status_code == 200 and self._is_submission_confirmed(submit_resp.text):
                logger.info("Đã tự động đăng ký thành công sự kiện: %s", event.analysis.event_title)
                return AutoRegistrationResult(
                    status="registered",
                    reason="Đã tự động điền và gửi Form đăng ký thành công!",
                    submitted_fields=submitted_summary,
                    final_form_url=final_url,
                    form_confirmed_points=form_has_points,
                )

            return AutoRegistrationResult(
                status="needs_manual",
                reason=f"Google Forms yêu cầu xác nhận trực tiếp trên trình duyệt (HTTP {submit_resp.status_code}).",
                final_form_url=final_url,
                form_confirmed_points=form_has_points,
            )
        except Exception as exc:
            logger.warning("Lỗi khi tự động điền Form %s: %s", event.registration_url, exc)
            return AutoRegistrationResult(
                status="failed",
                reason=f"Không thể tự điền Form ({exc}) — vui lòng bấm nút mở Form để điền tay.",
            )
        finally:
            if should_close:
                client.close()

    @staticmethod
    def _is_submission_confirmed(response_html: str) -> bool:
        """Verify Google Forms returned the confirmation screen and NOT a validation error form."""
        lower = response_html.lower()
        # If Google Forms re-rendered the editable form with required-field alerts, it failed validation
        if 'role="alert"' in lower and "freebirdformviewerviewitemsitemerror" in lower:
            return False
        confirmation_markers = (
            "freebirdformviewerviewresponseconfirmationmessage",
            "your response has been recorded",
            "câu trả lời của bạn đã được ghi lại",
            "phản hồi của bạn đã được ghi lại",
            "submit another response",
            "gửi phản hồi khác",
            "form_confirm",
        )
        if any(m in lower for m in confirmation_markers):
            return True
        # Also check absence of active <form action=".../formResponse"> input fields
        soup = BeautifulSoup(response_html, "lxml")
        return soup.find("form", attrs={"action": re.compile(r"formResponse")}) is None
