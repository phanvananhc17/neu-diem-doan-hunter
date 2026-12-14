"""Gemini AI filter (with built-in GitHub Models & heuristic fallbacks) for NEU Diem Doan events."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

import httpx
from google import genai
from google.genai import types
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from neu_hunter.models import EventAnalysis, RawItem
from neu_hunter.utils.links import pick_best_registration_url, rank_registration_links
from neu_hunter.utils.text import now_vn, strip_vietnamese_accents, truncate_text

logger = logging.getLogger(__name__)

GITHUB_MODELS_URL = "https://models.github.ai/inference/chat/completions"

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
   - has_penalty_risk: Đặt true nếu bài viết nêu bất kỳ quy định trừ điểm Đoàn, trừ điểm rèn luyện, điểm phạt, cấm đăng ký sự kiện sau nếu vắng mặt không phép, hoặc thu lệ phí/mua vé.
   - registration_url: CHỈ chọn link Form đăng ký trực tiếp (Google Forms, Microsoft Forms, link rút gọn tới form đăng ký...) có thật trong nội dung bài viết hoặc danh sách link đính kèm. TUYỆT ĐỐI KHÔNG tự bịa URL. Nếu không có link form trực tiếp thì trả về null.
"""

GITHUB_MODELS_JSON_HINT = """
Trả về DUY NHẤT 1 JSON object hợp lệ với đúng các trường sau:
{
  "is_neu_diem_doan_event": boolean,
  "diem_doan_status": "confirmed" | "likely" | "unlikely",
  "confidence": float (0.0 -> 1.0),
  "event_title": string,
  "organizer": string,
  "points_info": string | null,
  "event_time": string | null,
  "registration_deadline": string | null,
  "location": string | null,
  "registration_url": string | null,
  "has_penalty_risk": boolean,
  "penalty_note": string | null,
  "summary": string,
  "reason": string
}
"""


class GeminiEventFilter:
    """Classifies candidate items using Google Gemini, falling back to GitHub Models or heuristics."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-2.5-flash",
        min_confidence: float = 0.65,
        include_likely: bool = True,
        github_token: str = "",
        github_model: str = "openai/gpt-4o-mini",
        client: Any | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.model = model
        self.min_confidence = min_confidence
        self.include_likely = include_likely
        self.github_token = github_token.strip()
        self.github_model = github_model
        self._client = client
        self._http_client = http_client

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

    def _call_github_models(self, prompt: str) -> EventAnalysis:
        """Zero-secret AI inference via GitHub Models using built-in GITHUB_TOKEN."""
        headers = {
            "Authorization": f"Bearer {self.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.github_model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": SYSTEM_INSTRUCTION + "\n" + GITHUB_MODELS_JSON_HINT},
                {"role": "user", "content": prompt},
            ],
        }
        client = self._http_client or httpx.Client(timeout=30.0, follow_redirects=True)
        should_close = self._http_client is None
        try:
            resp = client.post(GITHUB_MODELS_URL, json=payload, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:160]}")
            data = resp.json()
            raw_json = (data["choices"][0]["message"]["content"] or "").strip()
            if raw_json.startswith("```"):
                raw_json = raw_json.strip("`")
                if raw_json.lower().startswith("json"):
                    raw_json = raw_json[4:].strip()
            return EventAnalysis.model_validate_json(raw_json)
        finally:
            if should_close:
                client.close()

    def analyze_heuristic(self, item: RawItem) -> tuple[EventAnalysis, str | None]:
        """Rule-based fallback when neither GEMINI_API_KEY nor GitHub Models is available."""
        combined = item.combined_text()
        norm_title = strip_vietnamese_accents(item.title)
        norm = strip_vietnamese_accents(combined)

        # For external media/RSS sources outside neu.edu.vn/yesneu.com, require explicit NEU mention
        if not any(d in item.url.lower() for d in ("neu.edu.vn", "yesneu.com")):
            if "kinh te quoc dan" not in norm and not re.search(r"\bneu\b", norm):
                return (
                    EventAnalysis(
                        is_neu_diem_doan_event=False,
                        diem_doan_status="unlikely",
                        confidence=0.95,
                        event_title=(item.title or "")[:140],
                        reason="Sự kiện không thuộc Đại học Kinh tế Quốc dân (NEU).",
                    ),
                    None,
                )

        # Reject obvious past recaps, award announcements, and general admissions policy news
        past_or_admin_markers = (
            "recap",
            "nhin lai",
            "tong ket",
            "be mac",
            "vinh danh",
            "trao giai",
            "cong bo ket qua",
            "xep thu",
            "cong van",
            "quy che",
            "chi dinh bch",
            "phuong an tuyen sinh",
            "lich thi",
            "tra bang",
        )
        has_open_title = any(k in norm_title for k in ("mo don", "dang ky", "tuan le diem doan"))
        if not has_open_title and any(m in norm_title for m in past_or_admin_markers):
            return (
                EventAnalysis(
                    is_neu_diem_doan_event=False,
                    diem_doan_status="unlikely",
                    confidence=0.9,
                    event_title=(item.title or "")[:140],
                    reason="Bài tổng kết/vinh danh/hành chính đã qua.",
                ),
                None,
            )

        validated_reg_url = pick_best_registration_url(
            ai_url=None,
            candidate_links=item.extracted_links,
            text=combined,
            source_url=item.url,
        )
        explicit_points = any(
            kw in norm
            for kw in (
                "diem doan",
                "diem hoat dong doan",
                "cong diem doan",
                "quy doi diem",
                "tuan le diem doan",
            )
        )
        has_open_reg = validated_reg_url is not None and any(
            kw in norm
            for kw in ("mo don", "dang ky tham gia", "dang ky tham du", "form dang ky", "link dang ky", "dong don")
        )
        is_event = (explicit_points and has_open_reg) or (
            has_open_reg
            and any(
                kw in norm
                for kw in (
                    "hoi thao",
                    "talkshow",
                    "workshop",
                    "toa dam",
                    "cuoc thi",
                    "hien mau",
                    "tinh nguyen",
                    "ngay hoi",
                    "dai nhac hoi",
                    "festival",
                )
            )
        )
        status = "confirmed" if explicit_points and is_event else ("likely" if is_event else "unlikely")
        conf = 0.88 if status == "confirmed" else (0.78 if is_event else 0.2)
        summary = truncate_text(item.content or item.title, max_chars=260)
        analysis = EventAnalysis(
            is_neu_diem_doan_event=is_event,
            diem_doan_status=status,  # type: ignore[arg-type]
            confidence=conf,
            event_title=(item.title or "Sự kiện sinh viên NEU")[:140],
            organizer=item.author or item.source_name,
            registration_url=validated_reg_url,
            summary=summary,
            reason="Phân tích tự động theo quy tắc từ khóa.",
        )
        return analysis, validated_reg_url

    def analyze(
        self,
        item: RawItem,
        reference_time: datetime | None = None,
    ) -> tuple[EventAnalysis, str | None]:
        """Analyze one RawItem via Gemini -> GitHub Models (zero-secret) -> Heuristic fallback."""
        prompt = self.build_prompt(item, reference_time=reference_time)

        if self.api_key or self._client is not None:
            analysis = self._call_gemini(prompt)
        elif self.github_token:
            try:
                analysis = self._call_github_models(prompt)
            except Exception as exc:
                logger.warning("GitHub Models không khả dụng (%s), chuyển sang bộ lọc quy tắc.", exc)
                return self.analyze_heuristic(item)
        else:
            return self.analyze_heuristic(item)

        validated_reg_url = pick_best_registration_url(
            ai_url=analysis.registration_url,
            candidate_links=item.extracted_links,
            text=item.combined_text(),
            source_url=item.url,
        )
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
