"""Student profile model and penalty/fee risk detector for NEU event forms."""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, Field

from neu_hunter.utils.text import strip_vietnamese_accents

AutoRegStatus = Literal[
    "registered",
    "blocked_penalty",
    "blocked_not_confirmed_points",
    "needs_manual",
    "no_form",
    "disabled",
    "failed",
]


class StudentProfile(BaseModel):
    """Personal student information used to auto-fill NEU event registration forms."""

    full_name: str = ""
    student_id: str = ""
    cohort: str = ""
    class_name: str = ""
    faculty: str = ""
    phone: str = ""
    email: str = ""
    student_email: str = ""
    facebook_url: str = ""
    date_of_birth: str = ""
    gender: str = ""
    university: str = "Đại học Kinh tế Quốc dân"

    def is_complete_for_autofill(self) -> bool:
        """Check minimum required fields to register for standard NEU forms."""
        return bool(
            self.full_name.strip()
            and self.student_id.strip()
            and self.phone.strip()
            and self.effective_personal_email()
        )

    def effective_cohort(self) -> str:
        """Return explicit cohort (e.g. 'K66') or infer from NEU student ID (1124xxxx -> K66)."""
        if self.cohort.strip():
            raw = self.cohort.strip()
            return raw if raw.upper().startswith("K") else f"K{raw}"
        msv = self.student_id.strip()
        if len(msv) >= 4 and msv.startswith("11") and msv[2:4].isdigit():
            adm_year = int(msv[2:4])  # e.g. 24 -> 2024 -> K66 (2024 - 1958 = 66)
            k_num = adm_year + 42
            if 60 <= k_num <= 75:
                return f"K{k_num}"
        return ""

    def effective_personal_email(self) -> str:
        if self.email.strip():
            return self.email.strip()
        return self.student_email.strip()

    def effective_student_email(self) -> str:
        if self.student_email.strip():
            return self.student_email.strip()
        if self.student_id.strip():
            return f"{self.student_id.strip()}@st.neu.edu.vn"
        return self.email.strip()

    @classmethod
    def from_json_secret(cls, raw_json: str) -> StudentProfile | None:
        """Load StudentProfile from STUDENT_PROFILE_JSON environment secret."""
        if not raw_json or not raw_json.strip():
            return None
        data = json.loads(raw_json)
        if not isinstance(data, dict):
            return None
        profile = cls.model_validate(data)
        return profile if profile.is_complete_for_autofill() else None


class AutoRegistrationResult(BaseModel):
    """Outcome of attempting automatic form registration for one event."""

    status: AutoRegStatus
    reason: str = ""
    submitted_fields: dict[str, str] = Field(default_factory=dict)
    final_form_url: str | None = None
    form_confirmed_points: bool = False


# Strict patterns indicating absence penalty, point deduction, blacklisting, or entry fee
_PENALTY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(diem phat|bi phat|phat diem|tru\s+\d*\s*diem|bi tru diem|tru diem doan|tru diem ren luyen|tru diem hoat dong)\b"
        ),
        "Có quy định trừ điểm / điểm phạt",
    ),
    (
        re.compile(
            r"\b(danh sach den|blacklist|cam dang ky|han che dang ky|khong duoc dang ky cac su kien tiep)\b"
        ),
        "Có quy định vào danh sách hạn chế / cấm đăng ký nếu vắng",
    ),
    (
        re.compile(
            r"(vang mat|khong tham du|khong tham gia|bung su kien)[^.\n]{0,60}\b(tru|phat|ky luat|canh cao|han che)\b"
        ),
        "Xử phạt/trừ điểm nếu đăng ký nhưng vắng mặt",
    ),
    (
        re.compile(r"\b(le phi tham du|phi tham du|phi dang ky|dat coc|mua ve)\b"),
        "Sự kiện có thu phí / đặt cọc / mua vé",
    ),
]

_FREE_OVERRIDE_PATTERNS = (
    "mien phi tham du",
    "mien phi dang ky",
    "hoan toan mien phi",
    "khong thu phi",
    "ve vao cua tu do",
    "khong tru diem",
    "khong bi tru diem",
    "khong co diem phat",
)

_POINTS_CONFIRM_KEYWORDS = (
    "diem doan",
    "diem hoat dong doan",
    "cong diem doan",
    "quy doi diem",
    "quyen loi: diem doan",
    "cap diem doan",
)


def detect_penalty_or_fee_risk(text: str) -> str | None:
    """Return human-readable penalty/fee warning if any risk exists in text, else None."""
    if not text:
        return None
    norm = strip_vietnamese_accents(text)

    # Explicit "không có điểm phạt / không trừ điểm" should not trigger penalty regex
    scrubbed = norm
    for safe_phrase in ("khong tru diem", "khong bi tru diem", "khong co diem phat", "khong phat"):
        scrubbed = scrubbed.replace(safe_phrase, " ")

    for regex, reason in _PENALTY_PATTERNS:
        match = regex.search(scrubbed)
        if not match:
            continue
        # If it matched a fee phrase, check if the text explicitly says free entry
        if "thu phí" in reason and any(fp in norm for fp in _FREE_OVERRIDE_PATTERNS):
            continue
        return f"{reason} ('{match.group(0)}')"
    return None


def text_confirms_diem_doan(text: str) -> bool:
    """Return True if text explicitly confirms Điểm Đoàn benefit."""
    norm = strip_vietnamese_accents(text)
    return any(kw in norm for kw in _POINTS_CONFIRM_KEYWORDS)
