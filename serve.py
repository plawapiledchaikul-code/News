"""
serve.py — Static file server สำหรับ HTML pages ที่ bot generate
รัน: python serve.py
หรือ deploy output/ folder บน GitHub Pages / Netlify / Cloud Run
"""

import http.server
import socketserver
import os
from pathlib import Path

PORT = int(os.getenv("PORT", 8000))
OUTPUT_DIR = Path("output")
OUTPUT_DIR.mkdir(exist_ok=True)

# Auto-generate index page
def write_index():
    pages = sorted(OUTPUT_DIR.glob("*.html"), key=lambda p: p.stat().st_mtime, reverse=True)
    slot_colors = {
        "morning": "#EF9F27", "midday": "#1D9E75",
        "th_close": "#7F77DD", "us_open": "#E24B4A", "us_close": "#185FA5"
    }
    slot_icons = {
        "morning": "☀️", "midday": "🍱",
        "th_close": "🌆", "us_open": "🇺🇸", "us_close": "🌙"
    }
    slot_labels = {
        "morning": "Morning Synthesis", "midday": "Midday Digest",
        "th_close": "TH Market Close", "us_open": "US Open Flash", "us_close": "US Close Wrap"
    }

    cards = ""
    for p in pages[:20]:
        name = p.stem
        parts = name.rsplit("_", 1)
        slot_key = parts[0] if len(parts) == 2 else name
        date_str = parts[1] if len(parts) == 2 else ""
        color = slot_colors.get(slot_key, "#888")
        icon = slot_icons.get(slot_key, "📰")
        label = slot_labels.get(slot_key, slot_key)
        cards += f"""
        <a class="card" href="{p.name}" style="border-top:3px solid {color}">
          <div class="card-icon">{icon}</div>
          <div class="card-label">{label}</div>
          <div class="card-date">{date_str}</div>
        </a>"""

    html = f"""<!DOCTYPE html>
<html lang="th">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Market Intelligence — All Reports</title>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Thai:wght@400;500&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:'IBM Plex Sans Thai',sans-serif;background:#f8f5f0;color:#0e0e0e;min-height:100vh}}
.topbar{{background:#0e0e0e;color:#fff;padding:0 1.5rem;height:44px;display:flex;align-items:center;justify-content:space-between}}
.brand{{font-family:'IBM Plex Mono',monospace;font-size:12px;letter-spacing:.08em;color:#fff;text-decoration:none}}
.sub{{font-family:'IBM Plex Mono',monospace;font-size:11px;color:#666}}
.wrap{{max-width:900px;margin:0 auto;padding:2rem 1.5rem}}
h1{{font-size:1.4rem;font-weight:500;margin-bottom:.25rem}}
.intro{{font-size:13px;color:#666;margin-bottom:1.5rem}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px}}
.card{{background:#fff;border:0.5px solid #d8d4cc;border-radius:6px;padding:1rem;text-decoration:none;color:#0e0e0e;transition:border-color .15s;display:block}}
.card:hover{{border-color:#0e0e0e}}
.card-icon{{font-size:20px;margin-bottom:6px}}
.card-label{{font-size:13px;font-weight:500;margin-bottom:3px}}
.card-date{{font-family:'IBM Plex Mono',monospace;font-size:11px;color:#888}}
.empty{{font-size:13px;color:#888;padding:2rem 0}}
</style>
</head>
<body>
<div class="topbar">
  <a class="brand" href="/">MARKET INTELLIGENCE</a>
  <div class="sub">All Reports</div>
</div>
<div class="wrap">
  <h1>รายงานทั้งหมด</h1>
  <p class="intro">Market Intelligence Bot · อัปเดตอัตโนมัติ 5 รอบต่อวัน</p>
  <div class="grid">
    {"".join(cards) if cards else '<p class="empty">ยังไม่มีรายงาน — รัน bot แล้วกลับมาดูใหม่</p>'}
  </div>
</div>
</body>
</html>"""
    (OUTPUT_DIR / "index.html").write_text(html, encoding="utf-8")

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(OUTPUT_DIR), **kwargs)
    def log_message(self, format, *args):
        pass  # suppress access log

write_index()
print(f"Serving Market Intelligence pages at http://localhost:{PORT}")
print(f"Index: http://localhost:{PORT}/index.html")
print("Press Ctrl+C to stop.")

with socketserver.TCPServer(("", PORT), Handler) as httpd:
    httpd.serve_forever()
