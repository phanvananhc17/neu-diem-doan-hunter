"""Tests for Gemini AI event filter and URL anti-hallucination guard."""

from types import SimpleNamespace

from neu_hunter.ai.gemini_filter import GeminiEventFilter
from neu_hunter.models import EventAnalysis, RawItem


class FakeGeminiModels:
    def __init__(self, returned_analysis: EventAnalysis) -> None:
        self.returned_analysis = returned_analysis
        self.last_prompt: str = ""
        self.last_model: str = ""

    def generate_content(self, *, model: str, contents: str, config):
        self.last_model = model
        self.last_prompt = contents
        return SimpleNamespace(parsed=self.returned_analysis, text=self.returned_analysis.model_dump_json())


def test_gemini_filter_validates_form_url_and_thresholds():
    raw_item = RawItem(
        source_type="facebook_page",
        source_name="Đoàn Thanh niên NEU",
        url="https://www.facebook.com/YouthNEU/posts/555",
        title="Mở đơn Talkshow FinTech NEU (+5 điểm Đoàn)",
        content="Đăng ký ngay tại https://forms.gle/FinTechNEU2026 trước 23h59 ngày 08/12/2026.",
        extracted_links=["https://forms.gle/FinTechNEU2026"],
        priority="high",
    )
    ai_output = EventAnalysis(
        is_neu_diem_doan_event=True,
        diem_doan_status="confirmed",
        confidence=0.92,
        event_title="Talkshow FinTech NEU 2026",
        organizer="Đoàn Thanh niên NEU",
        points_info="+5 điểm Đoàn",
        event_time="18h00 ngày 10/12/2026",
        registration_deadline="23h59 ngày 08/12/2026",
        location="Hội trường A2 NEU",
        # Deliberately return a slightly different/hallucinated URL to test guard fallback
        registration_url="https://forms.gle/HALLUCINATED_LINK",
        summary="Talkshow chia sẻ kiến thức FinTech cho sinh viên NEU, được cộng 5 điểm Đoàn.",
        reason="Nêu rõ cộng +5 điểm Đoàn và có form mở đăng ký.",
    )
    fake_models = FakeGeminiModels(ai_output)
    fake_client = SimpleNamespace(models=fake_models)

    ai_filter = GeminiEventFilter(
        api_key="test-key",
        model="gemini-2.5-flash",
        min_confidence=0.65,
        include_likely=True,
        client=fake_client,
    )

    analysis, reg_url = ai_filter.analyze(raw_item)
    assert fake_models.last_model == "gemini-2.5-flash"
    assert "https://forms.gle/FinTechNEU2026" in fake_models.last_prompt
    assert reg_url == "https://forms.gle/FinTechNEU2026"
    assert analysis.registration_url == "https://forms.gle/FinTechNEU2026"
    assert ai_filter.should_notify(analysis) is True


def test_gemini_filter_respects_include_likely_flag():
    likely_event = EventAnalysis(
        is_neu_diem_doan_event=True,
        diem_doan_status="likely",
        confidence=0.80,
        event_title="Workshop Kỹ năng viết CV NEU",
    )
    strict_filter = GeminiEventFilter(api_key="k", include_likely=False)
    permissive_filter = GeminiEventFilter(api_key="k", include_likely=True)

    assert strict_filter.should_notify(likely_event) is False
    assert permissive_filter.should_notify(likely_event) is True
