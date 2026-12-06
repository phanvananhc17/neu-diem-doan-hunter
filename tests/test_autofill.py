"""Tests for Penalty Guard, NEU Google Form parsing, field mapping, and auto-submission."""

import json
from datetime import datetime
from urllib.parse import parse_qs

import httpx

from neu_hunter.autofill.field_mapper import FormQuestion, match_question_answer
from neu_hunter.autofill.form_filler import EventAutoRegistrar, parse_google_form_html
from neu_hunter.autofill.profile import StudentProfile, detect_penalty_or_fee_risk
from neu_hunter.models import DiscoveredEvent, EventAnalysis, RawItem
from neu_hunter.utils.text import VN_TZ


def _sample_profile() -> StudentProfile:
    return StudentProfile(
        full_name="Nguyễn Văn An",
        student_id="11245678",
        cohort="",  # should auto-infer K66 from 1124xxxx
        class_name="CNTT 66A",
        faculty="Khoa Công nghệ thông tin",
        phone="0912345678",
        email="nguyenvanan@gmail.com",
        facebook_url="https://www.facebook.com/nguyenvanan.neu",
        date_of_birth="15/08/2006",
        gender="Nam",
    )


def _build_mock_google_form_html(description: str, extra_questions: list | None = None) -> str:
    questions = [
        [101, "Họ và tên", None, 0, [[1550090845, None, 1]]],
        [102, "Mã sinh viên", None, 0, [[267943299, None, 1]]],
        [103, "Lớp chuyên ngành", None, 0, [[1914197676, None, 1]]],
        [
            104,
            "Khoa/Viện",
            None,
            3,
            [
                [
                    393328339,
                    [
                        ["Viện Quản trị Kinh doanh"],
                        ["Khoa Công nghệ thông tin"],
                        ["Viện Ngân hàng - Tài chính"],
                    ],
                    1,
                ]
            ],
        ],
        [
            105,
            "Bạn là sinh viên khóa mấy?",
            None,
            2,
            [[999111222, [["K65"], ["K66"], ["K67"], ["K68"]], 1]],
        ],
        [106, "Số điện thoại cá nhân", None, 0, [[567452941, None, 1]]],
        [107, "Email cá nhân", None, 0, [[274866244, None, 1]]],
        [108, "Email sinh viên (@st.neu.edu.vn)", None, 0, [[888777666, None, 1]]],
        # Multi-page section break like BSNEU Music Festival
        [109, "Cảm ơn bạn đã đăng ký tham dự!", None, 8, None],
    ]
    if extra_questions:
        questions.extend(extra_questions)

    fb_data = [
        None,
        [description, questions],
        "/forms",
        "MỞ ĐƠN ĐĂNG KÝ SỰ KIỆN NEU",
    ]
    return f"""<!DOCTYPE html>
<html>
<body>
  <form action="https://docs.google.com/forms/d/e/TEST_FORM_ID/formResponse" method="POST">
    <input type="hidden" name="fvv" value="1" />
    <input type="hidden" name="pageHistory" value="0" />
    <input type="hidden" name="fbzx" value="-777888999" />
  </form>
  <script type="text/javascript">var FB_PUBLIC_LOAD_DATA_ = {json.dumps(fb_data, ensure_ascii=False)};</script>
</body>
</html>"""


def test_student_profile_infers_cohort_and_neu_email():
    p = _sample_profile()
    assert p.effective_cohort() == "K66"
    assert p.effective_student_email() == "11245678@st.neu.edu.vn"


def test_penalty_detector_catches_deductions_and_allows_safe_events():
    assert (
        detect_penalty_or_fee_risk(
            "Lưu ý: Sinh viên đăng ký nhưng vắng mặt không lý do sẽ bị trừ 5 điểm Đoàn."
        )
        is not None
    )
    assert (
        detect_penalty_or_fee_risk("Nếu bùng sự kiện sẽ bị đưa vào danh sách đen cấm đăng ký.")
        is not None
    )
    assert detect_penalty_or_fee_risk("Lệ phí tham dự: 50.000đ/người.") is not None

    # Safe phrases should NOT be blocked
    assert (
        detect_penalty_or_fee_risk(
            "Quyền lợi: Cộng +5 điểm Đoàn. Sự kiện hoàn toàn miễn phí tham dự và không trừ điểm!"
        )
        is None
    )


def test_auto_registrar_submits_safe_diem_doan_google_form():
    html = _build_mock_google_form_html(
        description="✨ QUYỀN LỢI: ĐIỂM ĐOÀN KHI THAM DỰ CHƯƠNG TRÌNH. Sự kiện hoàn toàn miễn phí!"
    )
    captured_post_body = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_post_body
        url = str(request.url)
        if url == "https://forms.gle/SafeEvent2026":
            return httpx.Response(
                302,
                headers={"Location": "https://docs.google.com/forms/d/e/TEST_FORM_ID/viewform"},
            )
        if url == "https://docs.google.com/forms/d/e/TEST_FORM_ID/viewform":
            return httpx.Response(200, text=html)
        if url == "https://docs.google.com/forms/d/e/TEST_FORM_ID/formResponse":
            captured_post_body = request.content.decode()
            return httpx.Response(
                200,
                text='<div class="freebirdFormviewerViewResponseConfirmationMessage">Câu trả lời của bạn đã được ghi lại.</div>',
            )
        return httpx.Response(404)

    event = DiscoveredEvent(
        event_key="evt_safe",
        item=RawItem(
            source_type="neu_rss",
            source_name="Viện QTKD NEU",
            url="https://bsneu.neu.edu.vn/su-kien-am-nhac",
            title="Mở đơn Đại nhạc hội NEU 2026",
            content="Mở đơn đăng ký tham dự ngay hôm nay!",
        ),
        analysis=EventAnalysis(
            is_neu_diem_doan_event=True,
            diem_doan_status="likely",  # Form itself confirms Điểm Đoàn -> should upgrade to confirmed!
            confidence=0.90,
            event_title="Đại nhạc hội NEU 2026",
            registration_url="https://forms.gle/SafeEvent2026",
        ),
        registration_url="https://forms.gle/SafeEvent2026",
        discovered_at=datetime(2026, 12, 6, 10, 0, tzinfo=VN_TZ),
    )

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        registrar = EventAutoRegistrar(profile=_sample_profile(), enabled=True, http_client=client)
        res = registrar.try_register(event)

    assert res.status == "registered"
    assert event.analysis.diem_doan_status == "confirmed"
    parsed_form = parse_qs(captured_post_body)
    assert parsed_form["entry.1550090845"] == ["Nguyễn Văn An"]
    assert parsed_form["entry.267943299"] == ["11245678"]
    assert parsed_form["entry.1914197676"] == ["CNTT 66A"]
    assert parsed_form["entry.393328339"] == ["Khoa Công nghệ thông tin"]
    assert parsed_form["entry.999111222"] == ["K66"]
    assert parsed_form["entry.567452941"] == ["0912345678"]
    assert parsed_form["entry.274866244"] == ["nguyenvanan@gmail.com"]
    assert parsed_form["entry.888777666"] == ["11245678@st.neu.edu.vn"]
    # Multi-page pageHistory ("0,1") must be sent so Section 2 forms succeed
    assert parsed_form["pageHistory"] == ["0,1"]


def test_auto_registrar_blocks_hidden_penalty_inside_google_form():
    # Post looks completely innocent, but inside the Google Form there is a penalty rule!
    html = _build_mock_google_form_html(
        description=(
            "Quyền lợi: Cộng 5 điểm Đoàn. "
            "LƯU Ý: Sinh viên đăng ký nhưng vắng mặt không lý do sẽ bị trừ 5 điểm hoạt động Đoàn."
        )
    )
    post_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_called
        if request.method == "POST":
            post_called = True
        return httpx.Response(200, text=html)

    event = DiscoveredEvent(
        event_key="evt_penalty",
        item=RawItem(
            source_type="facebook_page",
            source_name="LCĐ Khoa X",
            url="https://www.facebook.com/YouthNEU/posts/123",
            title="Talkshow Kỹ năng (+5 điểm Đoàn)",
            content="Đăng ký tham gia để nhận 5 điểm Đoàn!",
        ),
        analysis=EventAnalysis(
            is_neu_diem_doan_event=True,
            diem_doan_status="confirmed",
            confidence=0.95,
            event_title="Talkshow Kỹ năng",
            registration_url="https://docs.google.com/forms/d/e/PENALTY_FORM/viewform",
        ),
        registration_url="https://docs.google.com/forms/d/e/PENALTY_FORM/viewform",
        discovered_at=datetime(2026, 12, 6, 10, 0, tzinfo=VN_TZ),
    )

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        registrar = EventAutoRegistrar(profile=_sample_profile(), enabled=True, http_client=client)
        res = registrar.try_register(event)

    assert res.status == "blocked_penalty"
    assert post_called is False


def test_parse_and_refuse_unknown_required_field():
    html = _build_mock_google_form_html(
        description="Quyền lợi: Cộng 5 điểm Đoàn.",
        extra_questions=[[201, "Nhập tên đội thi gồm 4 thành viên của bạn", None, 0, [[444555666, None, 1]]]],
    )
    parsed = parse_google_form_html(html, "https://docs.google.com/forms/d/e/TEAM/viewform")
    assert parsed is not None
    team_q = FormQuestion(
        question_id="201",
        entry_id="entry.444555666",
        title="Nhập tên đội thi gồm 4 thành viên của bạn",
        required=True,
    )
    assert match_question_answer(team_q, _sample_profile()) is None
