"""Smart field matcher mapping NEU registration questions & options to StudentProfile."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from neu_hunter.autofill.profile import StudentProfile
from neu_hunter.utils.text import strip_vietnamese_accents


@dataclass
class FormQuestion:
    """Parsed question from a Google Form or web registration form."""

    question_id: str
    entry_id: str
    title: str
    description: str = ""
    field_type: str = "text"  # text, paragraph, radio, dropdown, checkbox, date, file, unknown
    required: bool = False
    options: list[str] = field(default_factory=list)


# Questions that should NEVER be guessed automatically if required
_UNSAFE_QUESTION_KEYWORDS = (
    "anh chup",
    "minh chung",
    "chuyen khoan",
    "so tai khoan",
    "cccd",
    "can cuoc",
    "cmnd",
    "ten nhom",
    "ten doi",
    "doi thi",
    "thanh vien",
    "bai du thi",
    "cv ",
    "curriculum vitae",
    "portfolio",
    "ung tuyen ban",
    "nguyen vong ban",
)


def match_question_answer(question: FormQuestion, profile: StudentProfile) -> str | list[str] | None:
    """Map a single FormQuestion to a safe value from StudentProfile, or None if unknown."""
    if question.field_type == "file":
        return None

    norm_q = strip_vietnamese_accents(f"{question.title} {question.description}")

    # 0. Reject unsafe/complex questions (team registration, ID card, bank transfer, CTV interview)
    if any(bad in norm_q for bad in _UNSAFE_QUESTION_KEYWORDS):
        return None

    # Choice-based questions (radio / dropdown / checkbox)
    if question.options:
        return _match_choice_question(norm_q, question.options, question.field_type, profile)

    # Free-text questions
    raw_value = _match_text_question(norm_q, profile, required=question.required)
    return raw_value


def _match_text_question(norm_q: str, profile: StudentProfile, required: bool) -> str | None:
    # 1. Student Email vs Personal Email (check email BEFORE name/school!)
    if "email" in norm_q or "thu dien tu" in norm_q or "gmail" in norm_q:
        if any(k in norm_q for k in ("sinh vien", "truong", "outlook", "st.neu", "ms teams", "teams")):
            return profile.effective_student_email()
        return profile.effective_personal_email()

    # 2. Link Facebook
    if "facebook" in norm_q or "link fb" in norm_q or "trang ca nhan" in norm_q:
        return profile.facebook_url.strip() or None

    # 3. Student ID (Mã sinh viên / MSSV)
    if any(k in norm_q for k in ("ma sinh vien", "ma so sinh vien", "mssv", "msv")):
        return profile.student_id.strip() or None

    # 4. Phone number (Số điện thoại / SĐT / Zalo)
    if any(k in norm_q for k in ("dien thoai", "sdt", "so dt", "phone", "zalo", "lien he")):
        return profile.phone.strip() or None

    # 5. Date of birth
    if any(k in norm_q for k in ("ngay sinh", "nam sinh", "ngay thang nam sinh", "date of birth", "dob")):
        return profile.date_of_birth.strip() or None

    # 6. Gender
    if "gioi tinh" in norm_q or "gender" in norm_q:
        return profile.gender.strip() or None

    # 7. Class & Cohort combined (e.g. "Lớp - Khóa", "Lớp chuyên ngành")
    if re.search(r"\blop\b", norm_q):
        if "khoa" in norm_q and "vien" not in norm_q and profile.class_name and profile.effective_cohort():
            if profile.effective_cohort().lower() not in profile.class_name.lower():
                return f"{profile.class_name.strip()} - {profile.effective_cohort()}"
        return profile.class_name.strip() or None

    # 8. Cohort (Khóa: K66, K67, K68...) — avoid confusing "Khoa/Viện" with "Khóa"
    if (
        any(k in norm_q for k in ("khoa hoc", "nien khoa", "sinh vien khoa may", "ban thuoc khoa"))
        or (
            re.search(r"\bkhoa\b", norm_q)
            and "vien" not in norm_q
            and "nganh" not in norm_q
            and any(h in norm_q for h in ("k6", "k5", "k7", "nam thu", "sinh vien k", "khoa may"))
        )
    ):
        return profile.effective_cohort() or None

    # 9. Faculty / Institute (Khoa / Viện / Ngành) — strip "sinh vien" first so "vien" doesn't false-match
    norm_no_sv = norm_q.replace("sinh vien", " ").replace("ung vien", " ").replace("hoi vien", " ").replace("doan vien", " ")
    if (
        any(k in norm_no_sv for k in ("khoa/vien", "khoa / vien", "vien/khoa", "don vi hoc tap", "chuyen nganh", "nganh hoc"))
        or (re.search(r"\b(khoa|vien)\b", norm_no_sv) and not any(x in norm_no_sv for x in ("dieu khoan", "tai khoan", "khoa luan", "benh vien")))
    ):
        return profile.faculty.strip() or None

    # 10. University / School
    if any(k in norm_q for k in ("truong dai hoc", "truong hoc", "don vi truong", "university", "ban la sinh vien truong")):
        return profile.university.strip()

    # 11. Full Name (Họ và tên)
    if any(k in norm_q for k in ("ho va ten", "ho ten", "ten cua ban", "full name", "ten sinh vien")):
        return profile.full_name.strip() or None

    # 12. Question for speaker / expectations (common in NEU talkshows)
    if any(k in norm_q for k in ("cau hoi", "thac mac", "dien gia", "mong doi", "ky vong", "chia se", "loi nhan")):
        if not required:
            return ""
        return "Em rất mong được lắng nghe những chia sẻ thực tế từ diễn giả và Ban Tổ chức ạ. Em cảm ơn BTC!"

    return None


def _match_choice_question(
    norm_q: str,
    options: list[str],
    field_type: str,
    profile: StudentProfile,
) -> str | list[str] | None:
    clean_opts = [opt.strip() for opt in options if opt and opt.strip()]
    if not clean_opts:
        return None
    norm_opts = [(opt, strip_vietnamese_accents(opt)) for opt in clean_opts]

    def _wrap(chosen: str) -> str | list[str]:
        return [chosen] if field_type == "checkbox" else chosen

    # 1. Cohort choice (K65, K66, K67, K68...)
    cohort = strip_vietnamese_accents(profile.effective_cohort())  # e.g. "k66"
    if cohort and any(re.search(r"\bk6\d\b", no) for _, no in norm_opts):
        k_digits = cohort.lstrip("k")
        for orig, no in norm_opts:
            if cohort in no or (k_digits and f"khoa {k_digits}" in no):
                return _wrap(orig)

    # 2. Gender choice
    if ("gioi tinh" in norm_q or "gender" in norm_q) and profile.gender.strip():
        target_g = strip_vietnamese_accents(profile.gender)
        for orig, no in norm_opts:
            if no == target_g or target_g in no:
                return _wrap(orig)

    # 3. University / NEU student status
    if any(k in norm_q for k in ("sinh vien truong", "ban la sinh vien", "doi tuong", "truong")):
        for orig, no in norm_opts:
            if any(tok in no for tok in ("kinh te quoc dan", "neu", " Sinh vien trong truong".lower().strip())):
                return _wrap(orig)

    # 4. Faculty / Institute dropdown or radio
    if any(k in norm_q for k in ("khoa", "vien", "nganh")) and profile.faculty.strip():
        target_fac = strip_vietnamese_accents(profile.faculty)
        core_fac = re.sub(r"^(khoa|vien|truong)\s+", "", target_fac).strip()
        is_aep = any(tok in target_fac for tok in ("aep", "tien tien", "pohe", "dttt"))
        for orig, no in norm_opts:
            if core_fac and (core_fac in no or (len(no) >= 4 and no in target_fac)):
                return _wrap(orig)
            if is_aep and any(tok in no for tok in ("aep", "tien tien", "pohe", "dttt")):
                return _wrap(orig)

    # 5. Role / Attendance mode (prefer offline/audience)
    if any(k in norm_q for k in ("vai tro", "tu cach", "tham du voi")):
        for orig, no in norm_opts:
            if any(tok in no for tok in ("khan gia", "nguoi tham du", "sinh vien tham du", "tham gia")):
                return _wrap(orig)

    # 6. Referral channel ("Bạn biết đến sự kiện qua đâu?")
    if any(k in norm_q for k in ("biet den", "kenh truyen thong", "nguon thong tin", "qua dau", "qua kenh")):
        for orig, no in norm_opts:
            if any(tok in no for tok in ("fanpage", "facebook", "truyen thong", "website", "ban be")):
                return _wrap(orig)
        return _wrap(clean_opts[0])

    # 7. Commitment / Confirmation / Consent (ONLY reached after Penalty Guard passed!)
    if any(
        k in norm_q
        for k in ("cam ket", "xac nhan tham", "dong y", "tham du day du", "dung gio", "chac chan tham")
    ) or len(clean_opts) == 1:
        for orig, no in norm_opts:
            if any(
                neg in no for neg in ("khong tham", "khong dong y", "chua chac", "tu choi")
            ):
                continue
            if any(
                pos in no
                for pos in ("co", "dong y", "cam ket", "xac nhan", "tham gia", "tham du", "vang", "yes", "toi se")
            ):
                return _wrap(orig)
        if len(clean_opts) == 1:
            return _wrap(clean_opts[0])

    return None
