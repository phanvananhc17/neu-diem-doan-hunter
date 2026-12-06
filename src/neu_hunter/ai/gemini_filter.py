"""Gemini AI filter & structured extractor for NEU Diem Doan events."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from google import genai
from google.genai import types
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from neu_hunter.models import EventAnalysis, RawItem
from neu_hunter.utils.links import pick_best_registration_url, rank_registration_links
from neu_hunter.utils.text import now_vn, truncate_text

logger = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = """Bạn là trợ lý AI chuyên săn sự kiện cộng Điểm Đoàn / Điểm hoạt động Đoàn cho sinh viên Đại học Kinh tế Quốc dân (NEU - National Economics University).

Nhiệm vụ của bạn là đọc một bài đăng Facebook hoặc bài viết từ Website/RSS của các Khoa, Viện, Đoàn Thanh niên, Hội Sinh viên NEU và đánh giá chính xác:
1. Đây có phải là một SỰ KIỆN / HOẠT ĐỘNG / CUỘC THI / HỘI THẢO / TALKSHOW / WORKSHOP / TỌA ĐÀM / HIẾN MÁU / TÌNH NGUYỆN / TUẦN LỄ NỘP MINH CHỨNG ĐIỂM ĐOÀN dành cho sinh viên NEU đang mở đăng ký hoặc sắp diễn ra hay không?
2. LOẠI BỎ (is_neu_diem_doan_event = false, diem_doan_status = "unlikely") các trường hợp sau:
   - Bài viết tổng kết, nhìn lại, bế mạc, trao giải, chúc mừng sự kiện ĐÃ DIỄN RA xong.
   - Thông báo hành chính không liên quan đến săn điểm Đoàn (lịch thi, trả bằng, học phí, tuyển dụng giảng viên, đón tiếp đoàn công tác, tin lãnh đạo, đề án tuyển sinh).
   - Sự kiện của trường khác KHÔNG dành cho sinh viên NEU và không liên quan điểm Đoàn NEU.
   - Bài viết có hạn đăng ký hoặc ngày diễn ra ĐÃ QUA so với thời điểm hiện tại.
   - Bài viết bán hàng, quảng cáo khóa học thương mại không phải hoạt động Đoàn - Hội - Khoa - Viện NEU.
3. PHÂN LOẠI diem_doan_status:
   - "confirmed": Bài viết nêu rõ có cộng điểm Đoàn, cấp điểm hoạt động Đoàn, quy đổi điểm Đoàn, điểm rèn luyện Đoàn hoặc là Tuần lễ nộp minh chứng Điểm Đoàn NEU.
   - "likely": Sự kiện chính thức đang mở đơn đăng ký cho sinh viên NEU tham gia do Đoàn Thanh niên NEU, Hội Sinh viên NEU, Liên chi Đoàn, Khoa/Viện hoặc CLB trực thuộc NEU tổ chức (thường được cộng điểm Đoàn).
   - "unlikely": Không đạt yêu cầu.
4. TRÍCH XUẤT CHÍNH XÁC:
   - Tên sự kiện ngắn gọn, rõ ràng.
   - Đơn vị tổ chức, số điểm Đoàn (nếu nêu), thời gian diễn ra, hạn đăng ký, địa điểm.
   - registration_url: CHỈ chọn link Form đăng ký trực tiếp (Google Forms, Microsoft Forms, link rút gọn tới form đăng ký...) có thật trong nội dung bài viết hoặc danh sách link đính kèm. TUYỆT ĐỐI KHÔNG tự bịa URL. Nếu không có link form trực tiếp thì trả về null.
"""


class GeminiEventFilter:
    """Classifies candidate items and extracts structured NEU event fields using Google GenAI."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-2.5-flash",
        min_confidence: float = 0.65,
        include_likely: bool = True,
        client: Any | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.model = model
        self.min_confidence = min_confidence
        self.include_likely = include_likely
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            if not self.api_key:
                raise RuntimeError("Thiếu GEMINI_API_KEY để chạy bộ lọc Gemini AI.")
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    def build_prompt(self, item: RawItem, reference_time: datetime | None = None) -> str:
        """Build structured prompt including current VN time and ranked link candidates."""
        ref_dt = reference_time or now_vn()
        ranked_links = rank_registration_links(
            item.extracted_links,
            text=item.combined_text(),
            source_url=item.url,
        )
        links_section = (
            "\n".join(f"- {r.url} (score={r.score}, {r.reason})" for r in ranked_links[:12])
            if ranked_links
            else "(Không phát hiện link ngoài nào trong bài viết)"
        )
        published_str = (
            item.published_at.strftime("%Y-%m-%d %H:%M GMT+7") if item.published_at else "Không rõ"
        )
        body = truncate_text(item.combined_text(), max_chars=5500)

        return (
            f"Thời điểm hiện tại (giờ Việt Nam GMT+7): {ref_dt.strftime('%Y-%m-%d %H:%M (%A)')}\n"
            f"Nguồn thu thập: {item.source_name} ({item.source_type})\n"
            f"Tác giả/Trang: {item.author or item.source_name}\n"
            f"Ngày đăng: {published_str}\n"
            f"URL bài viết gốc: {item.url}\n\n"
            f"Danh sách đường dẫn tìm thấy trong bài viết / bình luận:\n{links_section}\n\n"
            f"--- NỘI DUNG BÀI VIẾT ---\n{body}\n--- HẾT NỘI DUNG ---"
        )

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=2, min=2, max=20),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    def _call_gemini(self, prompt: str) -> EventAnalysis:
        client = self._get_client()
        response = client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                response_schema=EventAnalysis,
                temperature=0.1,
            ),
        )
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, EventAnalysis):
            return parsed
        if parsed is not None:
            return EventAnalysis.model_validate(parsed)

        raw_text = getattr(response, "text", None) or ""
        if not raw_text.strip():
            raise ValueError("Gemini trả về phản hồi rỗng.")
        return EventAnalysis.model_validate_json(raw_text)

    def analyze_heuristic(self, item: RawItem) -> tuple[EventAnalysis, str | None]:
        """Rule-based fallback when GEMINI_API_KEY is not configured yet."""
        from neu_hunter.utils.text import strip_vietnamese_accents

        combined = item.combined_text()
        norm = strip_vietnamese_accents(combined)
        validated_reg_url = pick_best_registration_url(
            ai_url=None,
            candidate_links=item.extracted_links,
            text=combined,
            source_url=item.url,
        )
        explicit_points = any(
            kw in norm
            for kw in ("diem doan", "diem hoat dong doan", "cong diem doan", "quy doi diem", "tuan le diem doan")
        )
        has_open_reg = validated_reg_url is not None or any(
            kw in norm for kw in ("mo don", "dang ky tham gia", "dang ky tham du", "form dang ky", "link dang ky")
        )
        is_event = explicit_points or (
            has_open_reg
            and any(
                kw in norm
                for kw in ("hoi thao", "talkshow", "workshop", "toa dam", "cuoc thi", "hien mau", "tinh nguyen", "ngay hoi")
            )
        )
        status = "confirmed" if explicit_points else ("likely" if is_event else "unlikely")
        conf = 0.85 if explicit_points else (0.72 if is_event else 0.2)
        summary = truncate_text(item.content or item.title, max_chars=260)
        analysis = EventAnalysis(
            is_neu_diem_doan_event=is_event,
            diem_doan_status=status,  # type: ignore[arg-type]
            confidence=conf,
            event_title=(item.title or "Sự kiện sinh viên NEU")[:140],
            organizer=item.author or item.source_name,
            registration_url=validated_reg_url,
            summary=summary,
            reason="Phân tích tự động theo quy tắc từ khóa (chưa đặt GEMINI_API_KEY).",
        )
        return analysis, validated_reg_url

    def analyze(
        self,
        item: RawItem,
        reference_time: datetime | None = None,
    ) -> tuple[EventAnalysis, str | None]:
        """Analyze one RawItem and return (EventAnalysis, validated_registration_url)."""
        if not self.api_key and self._client is None:
            return self.analyze_heuristic(item)

        prompt = self.build_prompt(item, reference_time=reference_time)
        analysis = self._call_gemini(prompt)

        validated_reg_url = pick_best_registration_url(
            ai_url=analysis.registration_url,
            candidate_links=item.extracted_links,
            text=item.combined_text(),
            source_url=item.url,
        )
        # Keep model field consistent with validated URL
        analysis.registration_url = validated_reg_url
        return analysis, validated_reg_url

    def should_notify(self, analysis: EventAnalysis) -> bool:
        """Apply confidence and Diem Doan status thresholds."""
        if not analysis.is_neu_diem_doan_event:
            return False
        if analysis.confidence < self.min_confidence:
            return False
        if analysis.diem_doan_status == "confirmed":
            return True
        if analysis.diem_doan_status == "likely" and self.include_likely:
            return True
        return False
