# Market Intelligence Bot 📈

> LINE News Bot — Full Cycle · 5 slots · AI-powered · พร้อม link ดูรายงานเต็ม

## Architecture

```
RSS Feeds / Yahoo Finance
        ↓
   bot.py (scheduler)
        ↓
   Claude AI → สรุปข่าว + AI synthesis
        ↓
   generate_html() → output/slot_YYYY-MM-DD.html
        ↓
   LINE Push (Flex Message + link)
        ↓
   User คลิก → เปิด HTML full report บน browser
```

## 5 Slots

| Slot | เวลา ICT | บทบาท |
|------|----------|--------|
| ☀️ Morning Synthesis | 07:00 | รวม US close คืนก่อน + AI outlook TH |
| 🍱 Midday Digest | 12:30 | ข่าวสำคัญช่วงเช้า + SET ครึ่งวัน |
| 🌆 TH Market Close | 17:30 | สรุป TH + preview US คืนนี้ |
| 🇺🇸 US Open Flash | 21:30 | Wall St. เปิด + macro data |
| 🌙 US Close Wrap | 04:30 | US ปิด + raw data → รอเช้า |

## Setup

### 1. ติดตั้ง

```bash
git clone <your-repo>
cd market-intel-bot
pip install -r requirements.txt
```

### 2. ตั้งค่า .env

```bash
cp .env.example .env
# แก้ไข .env ใส่ค่าจริง
```

ค่าที่ต้องใส่:
- `LINE_CHANNEL_TOKEN` — จาก LINE Developers Console
- `LINE_USER_ID` — User ID หรือ Group ID (ขึ้นต้น U หรือ C)
- `ANTHROPIC_API_KEY` — จาก console.anthropic.com
- `BASE_URL` — URL ที่ host HTML pages

### 3. ขอ LINE Token

1. ไป https://developers.line.biz/console/
2. Create Channel → Messaging API
3. Messaging API tab → Issue "Channel access token (long-lived)"
4. เปิด Push Messages

### 4. รัน (Local ทดสอบ)

Terminal 1 — เปิด web server:
```bash
python serve.py
```

Terminal 2 — ทดสอบ slot เดียว:
```bash
python bot.py --slot morning     # ทดสอบ morning slot ทันที
python bot.py --slot all         # ทดสอบทุก slot
python bot.py                    # เปิด scheduler loop
```

## Deploy Options

### Option A: GitHub Pages (ฟรี — HTML only)

```bash
# 1. สร้าง repo บน GitHub
# 2. ตั้ง BASE_URL=https://yourusername.github.io/market-intel
# 3. Push output/ folder ขึ้น gh-pages branch
# ใช้ GitHub Actions run bot.py แล้ว push output ขึ้นทุกรอบ
```

### Option B: Google Cloud Run (แนะนำ — full server)

```bash
# สร้าง Dockerfile:
cat > Dockerfile << 'EOF'
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
CMD ["sh", "-c", "python serve.py & python bot.py"]
EOF

# Deploy:
gcloud run deploy market-intel \
  --source . \
  --region asia-southeast1 \
  --set-env-vars LINE_CHANNEL_TOKEN=xxx,LINE_USER_ID=xxx,ANTHROPIC_API_KEY=xxx \
  --allow-unauthenticated
```

### Option C: GitHub Actions (Cron — ฟรี)

สร้าง `.github/workflows/bot.yml`:

```yaml
name: Market Intelligence Bot
on:
  schedule:
    - cron: '0 0 * * 1-5'    # 07:00 ICT (UTC+7 = 00:00 UTC) weekdays
    - cron: '30 5 * * 1-5'   # 12:30 ICT
    - cron: '30 10 * * 1-5'  # 17:30 ICT
    - cron: '30 14 * * 1-5'  # 21:30 ICT
    - cron: '30 21 * * 1-5'  # 04:30 ICT (next day)
  workflow_dispatch:
    inputs:
      slot:
        description: 'Slot to run'
        required: true
        default: 'morning'

jobs:
  run-bot:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: '3.12' }
      - run: pip install -r requirements.txt
      - name: Run bot
        run: python bot.py --slot ${{ github.event.inputs.slot || 'morning' }}
        env:
          LINE_CHANNEL_TOKEN: ${{ secrets.LINE_CHANNEL_TOKEN }}
          LINE_USER_ID: ${{ secrets.LINE_USER_ID }}
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          BASE_URL: ${{ secrets.BASE_URL }}
      - name: Deploy to GitHub Pages
        uses: peaceiris/actions-gh-pages@v3
        with:
          github_token: ${{ secrets.GITHUB_TOKEN }}
          publish_dir: ./output
```

## ค่าใช้จ่าย

| รายการ | ปริมาณ/เดือน | ค่าใช้จ่าย |
|--------|-------------|------------|
| LINE Push API | 500 ฟรี | $0 |
| Claude API | ~150 calls × $0.003 | ~$0.45 |
| GitHub Actions | 2,000 min ฟรี | $0 |
| GitHub Pages | ฟรี | $0 |
| **รวม** | | **~$0.50/เดือน** |

## File Structure

```
market-intel-bot/
├── bot.py              ← main bot (scheduler + LINE push)
├── serve.py            ← static file server
├── requirements.txt
├── .env.example
├── .env                ← ← ← ห้าม commit ไป git!
├── seen.json           ← dedup database (auto-generated)
└── output/             ← HTML reports (auto-generated)
    ├── index.html
    ├── morning_2025-04-14.html
    ├── midday_2025-04-14.html
    └── ...
```
