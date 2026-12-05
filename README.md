# 🎓 NEU Điểm Đoàn Hunter

Bộ công cụ **tự động săn sự kiện Điểm Đoàn Đại học Kinh tế Quốc dân (NEU)** chạy hoàn toàn tự động mỗi **3.5 tiếng** trên GitHub Actions (hoặc Docker/VPS).

## ✨ Tính năng chính

- **Quét Facebook toàn diện qua Apify**:
  - **Fanpage chính thức**: Đoàn Thanh niên NEU (`YouthNEU`), Hội Sinh viên NEU (`HoiSinhVienNeu`), Đại học KTQD (`ktqdNEU`), Phòng CTCT & QLSV (`PhongCTCTQLSVDHKTQD`), và dễ dàng thêm Fanpage Liên chi Đoàn Khoa/Viện, CLB trong `config/sources.yaml`.
  - **Tìm kiếm theo từ khóa**: Tự động săn bài đăng công khai từ mọi CLB/LCĐ/Khoa theo từ khóa (`điểm đoàn NEU`, `cộng điểm đoàn NEU`, `talkshow NEU điểm đoàn`, `hội thảo NEU cộng điểm đoàn`,...).
  - Tự động đọc cả **bình luận nổi bật (`topComments`)** để bắt link Form đăng ký thường được admin đặt dưới comment.
- **Quét RSS & Website các Khoa/Viện NEU**:
  - Cấu hình sẵn **30 website & RSS chính thức** của Đoàn Thanh niên NEU (`youth.neu.edu.vn`), Cổng thông tin NEU (`neu.edu.vn`), Phòng CTCT&QLSV và đầy đủ các Khoa/Viện thuộc 3 Trường (Công nghệ, Kinh doanh, Kinh tế & Quản lý công) cùng các Viện lớn (Kế toán - Kiểm toán, Ngân hàng - Tài chính, ISME, AEP...).
  - Hỗ trợ song song RSS/Atom + tự động nhận diện RSS + cào HTML và vào chi tiết bài viết để lấy toàn bộ đường dẫn Form đăng ký.
- **Lọc thông minh bằng Gemini AI (`gemini-2.5-flash`)**:
  - Dùng Google GenAI SDK với **Structured Output (Pydantic)** để phân biệt chính xác sự kiện sắp diễn ra / đang mở đơn (loại bỏ bài tổng kết, nhìn lại, lịch thi, tin hành chính, sự kiện đã hết hạn).
  - Phân loại rõ **`✅ CHẮC CHẮN CÓ ĐIỂM ĐOÀN`** và **`⭐ TIỀM NĂNG CÓ ĐIỂM ĐOÀN`**, trích xuất số điểm, thời gian, hạn đăng ký, địa điểm, tóm tắt quyền lợi.
  - Chống AI tự bịa link: xác thực tuyệt đối `registration_url` với link thực tế trích xuất từ bài viết / bình luận (ưu tiên Google Forms, Microsoft Forms, Airtable, Typeform, link rút gọn đăng ký...).
- **Thông báo qua Gmail chuyên nghiệp kèm nút mở Form đăng ký**:
  - Email HTML tương thích đẹp trên cả Gmail Mobile & Desktop.
  - Có sẵn nút bấm nổi bật **`📝 MỞ FORM ĐĂNG KÝ NGAY →`** (khi phát hiện Form trực tiếp) + nút **`🔗 Xem bài viết gốc`**.
- **Chống trùng lặp 2 lớp**:
  - Lưu lịch sử tại `data/seen_events.json` (tự động commit lại vào repo sau mỗi lượt chạy) — chống trùng theo URL bài viết **và** chống trùng theo sự kiện (tránh gửi lặp khi 1 sự kiện được đăng đồng thời trên cả Facebook lẫn Website Khoa).
- **Chạy tự động mỗi 3.5 tiếng trên GitHub Actions**:
  - Các khung giờ quét theo **giờ Việt Nam (GMT+7)**: `07:00`, `10:30`, `14:00`, `17:30`, `21:00`, `00:30`, `04:00`.

---

## 🏗️ Kiến trúc hệ thống

```
┌─────────────────────────────────────────────────────────────────────────┐
│                    GitHub Actions (mỗi 3.5 tiếng)                       │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │
        ┌───────────────────────┴───────────────────────┐
        ▼                                               ▼
┌──────────────────────────────┐        ┌──────────────────────────────┐
│  Apify Facebook Collectors   │        │  NEU RSS & Website Collector │
│  • Fanpage Posts Scraper     │        │  • 30 trang Đoàn/Khoa/Viện   │
│  • Keyword Search Scraper    │        │  • Auto RSS + HTML Scraper   │
└──────────────┬───────────────┘        └──────────────┬───────────────┘
               └───────────────────┬───────────────────┘
                                   ▼
                 ┌───────────────────────────────────┐
                 │  Chống trùng URL + Lọc sơ bộ      │
                 │  (data/seen_events.json)          │
                 └─────────────────┬─────────────────┘
                                   ▼
                 ┌───────────────────────────────────┐
                 │  Gemini AI (gemini-2.5-flash)     │
                 │  Phân loại + Trích xuất + Link    │
                 └─────────────────┬─────────────────┘
                                   ▼
                 ┌───────────────────────────────────┐
                 │  Chống trùng sự kiện đa nguồn     │
                 │  Sắp xếp ưu tiên (Confirmed đầu)  │
                 └─────────────────┬─────────────────┘
                                   ▼
                 ┌───────────────────────────────────┐
                 │  Gmail SMTP HTML Notifier         │
                 │  Kèm nút "📝 MỞ FORM ĐĂNG KÝ"     │
                 └───────────────────────────────────┘
```

---

## 🚀 Hướng dẫn kích hoạt tự động trên GitHub Actions (5 phút)

### Bước 1: Chuẩn bị 3 khóa kết nối (miễn phí)

1. **Apify API Token** (gói Free có sẵn \$5 credit/tháng):
   - Đăng ký/đăng nhập tại [Apify Console](https://console.apify.com/).
   - Vào **Settings → Integrations** để copy **Personal API Token** (`apify_api_...`).
2. **Gemini API Key** (miễn phí Free Tier):
   - Truy cập [Google AI Studio](https://aistudio.google.com/apikey) → chọn **Create API key**.
3. **Gmail App Password** (Mật khẩu ứng dụng 16 ký tự):
   - Bật **Xác minh 2 bước (2-Step Verification)** cho tài khoản Google của bạn.
   - Truy cập [Google App Passwords](https://myaccount.google.com/apppasswords), tạo tên ứng dụng `NEU Diem Doan Hunter` và copy mật khẩu 16 ký tự.

### Bước 2: Thêm Secrets vào GitHub Repository

Vào repository này trên GitHub → **Settings** → **Secrets and variables** → **Actions** → tab **Secrets** → bấm **New repository secret** và thêm các mục sau:

| Tên Secret | Bắt buộc | Mô tả |
|---|---|---|
| `APIFY_API_TOKEN` | Khuyên dùng | Token Apify để quét Fanpage & từ khóa Facebook (nếu để trống, công cụ vẫn quét bình thường 30 Website/RSS NEU) |
| `GEMINI_API_KEY` | **Bắt buộc** | API Key từ Google AI Studio |
| `GMAIL_USER` | **Bắt buộc** | Địa chỉ Gmail dùng để gửi thông báo (VD: `sinhvien.neu@gmail.com`) |
| `GMAIL_APP_PASSWORD` | **Bắt buộc** | Mật khẩu ứng dụng 16 ký tự của Gmail |
| `GMAIL_RECIPIENTS` | Tùy chọn | Danh sách email nhận thông báo, phân tách bằng dấu phẩy (để trống sẽ gửi về chính `GMAIL_USER`) |

*(Tùy chọn)* Tại tab **Variables**, bạn có thể tinh chỉnh thêm:
- `GEMINI_MODEL` (mặc định: `gemini-2.5-flash`)
- `MIN_CONFIDENCE` (mặc định: `0.65`)
- `INCLUDE_LIKELY_EVENTS` (mặc định: `true` — đổi thành `false` nếu chỉ muốn nhận bài ghi rõ 100% "cộng điểm Đoàn")
- `MAX_ITEM_AGE_DAYS` (mặc định: `14`)

### Bước 3: Bật quyền ghi state & Chạy thử ngay

1. Vào **Settings → Actions → General → Workflow permissions**, đảm bảo chọn **Read and write permissions** (để workflow tự động cập nhật file `data/seen_events.json` chống gửi trùng).
2. Vào tab **Actions** → chọn workflow **San Su Kien Diem Doan NEU (Moi 3.5 Tieng)** → bấm **Run workflow**:
   - Tích `test_email: true` để nhận ngay 1 email mẫu kiểm tra kết nối Gmail và nút bấm Form.
   - Hoặc tích `dry_run: true` để quét thử và tải file `preview_email.html` từ mục Artifacts mà chưa gửi email.
3. Sau khi kiểm tra xong, hệ thống sẽ tự động chạy mỗi **3.5 tiếng**!

---

## ⚙️ Tùy chỉnh Fanpage, Từ khóa & Website Khoa/Viện

Mọi nguồn quét nằm gọn trong file [`config/sources.yaml`](config/sources.yaml):

- **Thêm Fanpage Liên chi Đoàn Khoa / CLB của bạn**:
  ```yaml
  apify:
    pages_scraper:
      pages:
        - name: "Liên chi Đoàn Khoa CNTT - NEU"
          url: "https://www.facebook.com/<ten-fanpage>/"
          priority: high
  ```
- **Thêm từ khóa săn trên Facebook**:
  Chỉnh mục `apify.search_scraper.keywords`.
- **Thêm/bớt Website hoặc RSS Khoa/Viện**:
  Chỉnh mục `web_sources.sites`.
- **Tiết kiệm credit Apify**:
  Bạn có thể giảm `results_limit_per_page` (mặc định `8`) hoặc `results_limit` (mặc định `30`), hoặc đặt `only_posts_newer_than: "1 day"`.

---

## 💻 Chạy trên máy cá nhân / VPS / Docker

### Cài đặt và chạy local

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# Điền APIFY_API_TOKEN, GEMINI_API_KEY, GMAIL_USER, GMAIL_APP_PASSWORD vào .env

# Kiểm tra cấu hình
neu-hunter validate-config

# Gửi email kiểm thử
neu-hunter test-email

# Chạy thử không gửi email (xuất preview ra output/preview_email.html)
neu-hunter run --dry-run

# Chạy thật 1 lượt
neu-hunter run

# Chạy nền liên tục mỗi 3.5 tiếng (210 phút)
neu-hunter daemon --interval-minutes 210
```

### Chạy bằng Docker (mỗi 3.5 tiếng)

```bash
docker build -t neu-diem-doan-hunter .
docker run -d --name neu-hunter --restart unless-stopped \
  --env-file .env \
  -v "$(pwd)/data:/app/data" \
  -v "$(pwd)/config:/app/config" \
  neu-diem-doan-hunter
```

### Chạy kiểm thử tự động (Tests & Lint)

```bash
ruff check src tests
pytest -v
```

---

## 📄 Giấy phép

MIT License.
