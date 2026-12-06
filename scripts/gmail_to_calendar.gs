/**
 * NEU Điểm Đoàn Hunter — Đồng bộ Gmail Xác Nhận -> Google Calendar Tự Động 24/7
 * Dành cho: phanmailinh2007@gmail.com
 *
 * Cơ chế hoạt động:
 * 1. Đọc danh sách các sự kiện Điểm Đoàn NEU đã được bot tự động đăng ký trên GitHub
 *    (từ file data/seen_events.json của repo phanvananhc17/neu-diem-doan-hunter).
 * 2. Quét hộp thư đến Gmail để tìm thư XÁC NHẬN THÀNH CÔNG từ Ban Tổ chức / Google Forms
 *    ("xác nhận đăng ký", "thư mời tham dự", "vé tham dự", "cảm ơn bạn đã đăng ký", v.v.).
 * 3. CHỈ KHI phát hiện đã có mail xác nhận thành công trong Gmail, script mới tự động
 *    tạo lịch sự kiện vào thẳng Google Calendar của bạn (kèm nhắc lịch trước 2 tiếng & 30 phút).
 */

const GITHUB_STATE_RAW_URL =
  'https://raw.githubusercontent.com/phanvananhc17/neu-diem-doan-hunter/main/data/seen_events.json';

const CONFIRMATION_KEYWORDS = [
  'xác nhận đăng ký',
  'xác nhận tham dự',
  'đăng ký thành công',
  'thư mời tham dự',
  'vé tham dự',
  'cảm ơn bạn đã đăng ký',
  'hẹn gặp bạn tại',
  'forms-receipts-noreply@google.com',
];

function syncConfirmedNeuEventsToCalendar() {
  const props = PropertiesService.getScriptProperties();
  const syncedMap = JSON.parse(props.getProperty('SYNCED_CALENDAR_EVENTS') || '{}');

  // 1. Tải danh sách sự kiện đã đăng ký từ GitHub repo
  const resp = UrlFetchApp.fetch(GITHUB_STATE_RAW_URL, { muteHttpExceptions: true });
  if (resp.getResponseCode() !== 200) {
    Logger.log('Không thể tải seen_events.json: HTTP ' + resp.getResponseCode());
    return;
  }

  const state = JSON.parse(resp.getContentText());
  const seenEvents = state.seen_events || {};

  // 2. Tìm các thư mới trong 14 ngày gần nhất ở Gmail
  const threads = GmailApp.search('newer_than:14d', 0, 50);
  const recentMessages = [];
  for (const thread of threads) {
    for (const msg of thread.getMessages()) {
      recentMessages.push({
        id: msg.getId(),
        subject: (msg.getSubject() || '').toLowerCase(),
        from: (msg.getFrom() || '').toLowerCase(),
        body: (msg.getPlainBody() || '').toLowerCase(),
        rawBody: msg.getPlainBody() || '',
      });
    }
  }

  const calendar = CalendarApp.getDefaultCalendar();

  for (const [eventKey, ev] of Object.entries(seenEvents)) {
    if (syncedMap[eventKey]) continue;

    const title = (ev.event_title || '').trim();
    if (!title) continue;

    // Tạo từ khóa nhận diện tên sự kiện
    const titleWords = title
      .toLowerCase()
      .replace(/[^a-zA-Z0-9À-ỹ\s]/g, ' ')
      .split(/\s+/)
      .filter((w) => w.length >= 4);

    // Kiểm tra xem trong Gmail đã có thư xác nhận cho sự kiện này chưa
    const matchedMail = recentMessages.find((m) => {
      const combined = m.subject + '\n' + m.body + '\n' + m.from;
      const hasConfirmPhrase = CONFIRMATION_KEYWORDS.some((kw) => combined.includes(kw));
      if (!hasConfirmPhrase) return false;

      // Khớp ít nhất 2 từ khóa đặc trưng của tên sự kiện
      let hits = 0;
      for (const w of titleWords) {
        if (combined.includes(w)) hits++;
      }
      return hits >= Math.min(2, titleWords.length);
    });

    if (!matchedMail) {
      continue; // Chưa có mail xác nhận -> chưa thêm vào Google Calendar
    }

    // Trích xuất ngày giờ diễn ra từ nội dung mail xác nhận (định dạng dd/mm/yyyy & hh:mm)
    const parsedWindow = parseVietnameseEventTime(matchedMail.rawBody);
    if (!parsedWindow) {
      Logger.log('Đã thấy mail xác nhận nhưng chưa rõ giờ cụ thể cho: ' + title);
      continue;
    }

    const calEvent = calendar.createEvent(
      '[Điểm Đoàn NEU] ' + title,
      parsedWindow.start,
      parsedWindow.end,
      {
        description:
          '✅ Đã có email xác nhận tham dự trong Gmail!\n' +
          '🔗 Bài gốc: ' + (ev.source_url || '') + '\n\n' +
          '--- Trích thư xác nhận ---\n' +
          matchedMail.rawBody.slice(0, 800),
      }
    );
    calEvent.addPopupReminder(30);
    calEvent.addPopupReminder(120);

    syncedMap[eventKey] = {
      addedAt: new Date().toISOString(),
      mailId: matchedMail.id,
      title: title,
    };
    Logger.log('Đã thêm vào Google Calendar: ' + title);
  }

  props.setProperty('SYNCED_CALENDAR_EVENTS', JSON.stringify(syncedMap));
}

function parseVietnameseEventTime(text) {
  const dateMatch = text.match(/(\d{1,2})[\/.-](\d{1,2})[\/.-](20\d{2})/);
  if (!dateMatch) return null;

  const day = parseInt(dateMatch[1], 10);
  const month = parseInt(dateMatch[2], 10) - 1;
  const year = parseInt(dateMatch[3], 10);

  let hour = 18;
  let minute = 0;
  const timeMatch = text.match(/(\d{1,2})\s*(?:h|:|giờ)\s*(\d{0,2})/i);
  if (timeMatch) {
    const h = parseInt(timeMatch[1], 10);
    const m = timeMatch[2] ? parseInt(timeMatch[2], 10) : 0;
    if (h >= 6 && h <= 22) {
      hour = h;
      minute = m;
    }
  }

  const start = new Date(year, month, day, hour, minute, 0);
  const end = new Date(start.getTime() + 2.5 * 60 * 60 * 1000);
  return { start, end };
}
