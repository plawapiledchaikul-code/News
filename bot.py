"""
Market Intelligence Bot — Full Cycle
5 slots: Morning Synthesis | Midday | TH Close | US Open | US Close
แต่ละ slot: ดึงข่าว → สรุปด้วย Claude → generate HTML page → push LINE พร้อม link

Usage:
    python bot.py                  # run scheduler loop
    python bot.py --slot morning   # run slot เดียวทันที (ทดสอบ)
    python bot.py --slot all       # run ทุก slot ทันที

Requirements:
    pip install requests feedparser anthropic schedule python-dotenv jinja2 yfinance
"""

import os, json, hashlib, time, logging, argparse, shutil
from datetime import datetime, date
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import feedparser
import anthropic
import schedule
from dotenv import load_dotenv
from jinja2 import Environment, FileSystemLoader

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

TZ = ZoneInfo("Asia/Bangkok")

# ─────────────────── CONFIG ───────────────────
LINE_TOKEN   = os.getenv("LINE_CHANNEL_TOKEN", "YOUR_LINE_CHANNEL_ACCESS_TOKEN")
LINE_TARGET  = os.getenv("LINE_USER_ID", "YOUR_USER_OR_GROUP_ID")
ANTHROPIC_KEY = os.getenv("ANTHROPIC_API_KEY", "YOUR_ANTHROPIC_KEY")

# URL ที่ host HTML pages (GitHub Pages / Cloud Run / etc.)
BASE_URL = os.getenv("BASE_URL", "http://localhost:8000")

OUTPUT_DIR = Path("output")   # HTML files saved here
SEEN_DB    = Path("seen.json")
OUTPUT_DIR.mkdir(exist_ok=True)

# ─────────────────── RSS SOURCES per SLOT ─────────────────────
FEEDS = {
    "morning": {
        "Reuters Finance":     "https://feeds.reuters.com/reuters/businessNews",
        "Bloomberg Markets":   "https://feeds.bloomberg.com/markets/news.rss",
        "Bangkok Post Biz":    "https://www.bangkokpost.com/rss/data/business.xml",
        "CNBC World Economy":  "https://feeds.nbcnews.com/nbcnews/public/business",
    },
    "midday": {
        "SET Market News":     "https://www.set.or.th/en/news/rss/news.xml",
        "Manager Online หุ้น": "https://mgronline.com/StockMarket/rss",
        "ThaiRath ธุรกิจ":     "https://www.thairath.co.th/rss/biz",
        "Krungthep Turakij":   "https://www.ktnews.com/rss/category/economy",
    },
    "th_close": {
        "SET Market News":     "https://www.set.or.th/en/news/rss/news.xml",
        "Reuters Finance":     "https://feeds.reuters.com/reuters/businessNews",
        "Bloomberg Markets":   "https://feeds.bloomberg.com/markets/news.rss",
    },
    "us_open": {
        "Reuters Finance":     "https://feeds.reuters.com/reuters/businessNews",
        "CNBC World Economy":  "https://feeds.nbcnews.com/nbcnews/public/business",
        "Bloomberg Markets":   "https://feeds.bloomberg.com/markets/news.rss",
        "MarketWatch":         "https://feeds.content.dowjones.io/public/rss/mw_realtimeheadlines",
    },
    "us_close": {
        "Reuters Finance":     "https://feeds.reuters.com/reuters/businessNews",
        "Bloomberg Markets":   "https://feeds.bloomberg.com/markets/news.rss",
        "CNBC World Economy":  "https://feeds.nbcnews.com/nbcnews/public/business",
    },
}

MAX_NEWS = 5

# ─────────────────── SLOT DEFINITIONS ─────────────────────────
SLOTS = {
    "morning":  {"time": "07:00", "label": "Morning Synthesis",   "icon": "☀️",  "color": "#EF9F27", "desc": "สรุปรวม US close คืน + outlook TH"},
    "midday":   {"time": "12:30", "label": "Midday Digest",       "icon": "🍱",  "color": "#1D9E75", "desc": "ข่าวสำคัญช่วงเช้า + SET ครึ่งวัน"},
    "th_close": {"time": "17:30", "label": "TH Market Close",     "icon": "🌆",  "color": "#7F77DD", "desc": "สรุปตลาด TH + preview US คืนนี้"},
    "us_open":  {"time": "21:30", "label": "US Open Flash",       "icon": "🇺🇸", "color": "#E24B4A", "desc": "Wall St. เปิด + macro data + AI impact"},
    "us_close": {"time": "04:30", "label": "US Close Wrap",       "icon": "🌙",  "color": "#185FA5", "desc": "US ปิด + raw data → รอ Morning Synthesis"},
}

# ─────────────────── HELPERS ──────────────────────────────────
def now_th(): return datetime.now(TZ)

def load_seen() -> set:
    return set(json.loads(SEEN_DB.read_text())) if SEEN_DB.exists() else set()

def save_seen(seen: set): SEEN_DB.write_text(json.dumps(list(seen)))

def hash_url(url: str) -> str: return hashlib.md5(url.encode()).hexdigest()

def fetch_news(slot_key: str) -> list[dict]:
    articles, seen = [], load_seen()
    for source, url in FEEDS.get(slot_key, {}).items():
        try:
            feed = feedparser.parse(url)
            for e in feed.entries[:10]:
                uid = hash_url(getattr(e, "link", getattr(e, "id", "")))
                if uid in seen: continue
                articles.append({
                    "uid": uid, "source": source,
                    "title": getattr(e, "title", ""),
                    "link":  getattr(e, "link", "#"),
                    "body":  getattr(e, "summary", "")[:800],
                    "published": getattr(e, "published", ""),
                })
        except Exception as ex:
            log.warning(f"RSS error [{source}]: {ex}")
    return articles[:MAX_NEWS]

def fetch_market_data() -> dict:
    """ดึงราคาตลาดจาก Yahoo Finance (ฟรี)"""
    try:
        import yfinance as yf
        tickers = {"^GSPC": "S&P 500", "^IXIC": "Nasdaq", "^N225": "Nikkei",
                   "BTC-USD": "Bitcoin", "GC=F": "Gold", "CL=F": "WTI Oil",
                   "THB=X": "THB/USD", "DX-Y.NYB": "DXY"}
        data = {}
        for sym, name in tickers.items():
            try:
                t = yf.Ticker(sym)
                h = t.history(period="2d")
                if len(h) >= 2:
                    prev, last = h["Close"].iloc[-2], h["Close"].iloc[-1]
                    chg = ((last - prev) / prev) * 100
                    data[name] = {"price": round(last, 2), "chg": round(chg, 2)}
            except: pass
        return data
    except ImportError:
        log.warning("yfinance not installed — skipping market data")
        return {}

# ─────────────────── CLAUDE AI ────────────────────────────────
def ai_summarize(slot_key: str, articles: list[dict], market: dict) -> str:
    client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)

    slot = SLOTS[slot_key]
    news_text = "\n".join([f"- [{a['source']}] {a['title']}: {a['body'][:300]}" for a in articles])
    market_text = "\n".join([f"- {k}: {v['price']} ({'+' if v['chg']>0 else ''}{v['chg']}%)" for k, v in market.items()])

    prompts = {
        "morning": f"""คุณเป็น Investment Consultant ของ Eastspring (Thailand) สรุป morning call สำหรับทีม
ข้อมูลตลาดโลก (US close คืนที่ผ่านมา):
{market_text}

ข่าวสำคัญ:
{news_text}

สรุป 3-4 ประโยค เน้น: (1) ทิศทาง US/Global (2) Impact ต่อ SET วันนี้ (3) Sector/หุ้นที่น่าจับตา (4) Key risk
ตอบเป็นภาษาไทย กระชับ actionable ไม่ต้องมีคำนำ""",

        "midday": f"""สรุปข่าว midday สำหรับ Investment Consultant
ข่าวในประเทศช่วงเช้า:
{news_text}

สรุป 2-3 ประโยค เน้น: ข่าวที่ impact portfolio มากสุด และ action point ถ้ามี
ตอบเป็นภาษาไทย""",

        "th_close": f"""สรุป TH market close และ preview US session คืนนี้
ข่าวและตัวเลข:
{news_text}
ตลาด: {market_text}

สรุป 2-3 ประโยค: (1) ภาพรวม SET วันนี้ (2) เหตุการณ์ US สำคัญคืนนี้ที่ต้องจับตา
ตอบเป็นภาษาไทย""",

        "us_open": f"""สรุปการเปิดตลาด US และ macro data สำหรับ investment team
ตลาด:
{market_text}
ข่าว:
{news_text}

สรุป 3 ประโยค: (1) sentiment US ช่วงเปิด (2) macro data สำคัญ (3) impact ต่อ SET/THB พรุ่งนี้
ตอบเป็นภาษาไทย actionable""",

        "us_close": f"""บันทึกข้อมูล US close สำหรับ Morning Synthesis พรุ่งนี้
ตลาด:
{market_text}
ข่าว:
{news_text}

สรุปข้อมูลดิบสั้น 2 ประโยค: ตัวเลขหลัก + ประเด็นที่ต้องนำไปวิเคราะห์เช้า
ตอบเป็นภาษาไทย""",
    }

    try:
        msg = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=400,
            messages=[{"role": "user", "content": prompts.get(slot_key, prompts["midday"])}]
        )
        return msg.content[0].text.strip()
    except Exception as e:
        log.error(f"Claude error: {e}")
        return "ไม่สามารถสรุปได้ในขณะนี้"

# ─────────────────── HTML PAGE GENERATOR ──────────────────────
HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="th">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta property="og:title" content="{{ slot.label }} — {{ date_th }}">
<meta property="og:description" content="{{ ai_summary[:120] }}">
<title>{{ slot.label }} — Market Intelligence</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400;700&family=IBM+Plex+Sans+Thai:wght@300;400;500&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
:root{--ink:#0e0e0e;--ink2:#3a3a3a;--ink3:#7a7a7a;--paper:#f8f5f0;--paper2:#eeeae3;--accent:{{ slot.color }};--border:#d8d4cc;--mono:'IBM Plex Mono',monospace;--serif:'Playfair Display',Georgia,serif;--sans:'IBM Plex Sans Thai',sans-serif}
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
body{font-family:var(--sans);background:var(--paper);color:var(--ink);font-size:15px;line-height:1.7;min-height:100vh}
.topbar{background:var(--ink);color:#fff;padding:0 1.5rem;height:44px;display:flex;align-items:center;justify-content:space-between}
.topbar-brand{font-family:var(--mono);font-size:12px;font-weight:500;color:#fff;text-decoration:none;letter-spacing:.08em}
.topbar-right{font-family:var(--mono);font-size:11px;color:#888}
.hero{background:var(--ink);color:#fff;padding:2.5rem 1.5rem 2rem;border-bottom:4px solid var(--accent)}
.hero-slot{font-family:var(--mono);font-size:11px;color:var(--accent);letter-spacing:.1em;margin-bottom:.75rem;display:flex;align-items:center;gap:8px}
.hero-slot::before{content:'';display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--accent)}
.hero-title{font-family:var(--serif);font-size:clamp(1.5rem,3.5vw,2.2rem);font-weight:700;line-height:1.25;margin-bottom:1rem;max-width:680px}
.hero-meta{display:flex;flex-wrap:wrap;gap:14px}
.hero-meta-item{font-family:var(--mono);font-size:11px;color:#888;display:flex;align-items:center;gap:5px}
.hero-meta-item span{color:#ccc}
.ticker-bar{background:var(--paper2);border-bottom:1px solid var(--border);padding:.6rem 1.5rem;display:flex;gap:1.5rem;overflow-x:auto;scrollbar-width:none;flex-wrap:wrap}
.tk{display:flex;align-items:baseline;gap:5px;white-space:nowrap}
.tk-n{font-family:var(--mono);font-size:10px;color:var(--ink3);font-weight:500}
.tk-v{font-family:var(--mono);font-size:13px;font-weight:500;color:var(--ink)}
.tk-c{font-family:var(--mono);font-size:11px}
.up{color:#1a5c38}.down{color:#c8102e}.flat{color:var(--ink3)}
.wrap{max-width:820px;margin:0 auto;padding:2rem 1.5rem 5rem}
.synth{background:var(--ink);color:#fff;border-radius:4px;padding:1.5rem;margin-bottom:2rem;border-left:4px solid var(--accent)}
.synth-label{font-family:var(--mono);font-size:10px;color:var(--accent);letter-spacing:.1em;margin-bottom:.75rem}
.synth-text{font-size:14px;line-height:1.75;color:#e0e0e0}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:1rem}
.chip{font-family:var(--mono);font-size:10px;padding:3px 10px;border-radius:2px;border:1px solid rgba(255,255,255,.15);color:#aaa}
.sh{display:flex;align-items:center;gap:10px;margin:2rem 0 1rem;padding-bottom:.5rem;border-bottom:2px solid var(--ink)}
.sh-icon{width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:13px;flex-shrink:0;background:var(--ink);color:#fff;border:1px solid #444}
.sh-title{font-family:var(--serif);font-size:1.1rem;font-weight:700;color:var(--ink)}
.sh-sub{font-family:var(--mono);font-size:11px;color:var(--ink3);margin-left:auto}
.news-list{display:flex;flex-direction:column;gap:1px;margin-bottom:1.5rem}
.ni{background:#fff;border:1px solid var(--border);border-radius:3px;padding:1rem 1.25rem;display:grid;grid-template-columns:1fr auto;gap:.75rem;align-items:start;transition:border-color .15s}
.ni:hover{border-color:var(--ink2)}
.ni-src{font-family:var(--mono);font-size:10px;color:var(--ink3);letter-spacing:.05em;margin-bottom:4px}
.ni-title{font-size:14px;font-weight:500;color:var(--ink);line-height:1.45;margin-bottom:6px}
.ni-body{font-size:13px;color:var(--ink2);line-height:1.6;margin-bottom:8px}
.ni-ai{font-size:12px;border-radius:3px;padding:5px 10px;line-height:1.5;background:#edf7f2;color:#1a5c38}
.ni-actions{display:flex;flex-direction:column;align-items:flex-end;gap:6px;padding-top:2px}
.ni-time{font-family:var(--mono);font-size:10px;color:var(--ink3)}
.ni-btn{font-family:var(--mono);font-size:11px;color:var(--ink3);text-decoration:none;border:1px solid var(--border);border-radius:3px;padding:4px 10px;white-space:nowrap;transition:all .15s;display:inline-block}
.ni-btn:hover{background:var(--ink);color:#fff;border-color:var(--ink)}
.dt{width:100%;border-collapse:collapse;margin-bottom:1.5rem;font-size:13px}
.dt thead th{font-family:var(--mono);font-size:10px;letter-spacing:.06em;color:var(--ink3);padding:6px 12px;text-align:left;border-bottom:2px solid var(--ink);background:var(--paper2)}
.dt tbody td{padding:9px 12px;border-bottom:1px solid var(--border)}
.dt tbody tr:hover{background:var(--paper2)}
.td-n{font-weight:500;color:var(--ink)}
.td-v{font-family:var(--mono);font-weight:500}
.share-bar{position:sticky;bottom:0;background:#fff;border-top:1px solid var(--border);padding:.75rem 1.5rem;display:flex;align-items:center;justify-content:space-between;gap:12px;z-index:10}
.share-label{font-size:12px;color:var(--ink3)}
.share-btn{font-family:var(--mono);font-size:11px;padding:7px 14px;border-radius:3px;border:none;cursor:pointer;font-weight:500;transition:all .15s}
.share-btn.line{background:#00b900;color:#fff}
.share-btn.copy{background:var(--paper2);color:var(--ink);border:1px solid var(--border)}
.share-btn.copy:active{background:var(--ink);color:#fff}
.footer{background:var(--ink);color:#555;padding:1.5rem;font-family:var(--mono);font-size:11px;text-align:center;line-height:1.9}
.footer strong{color:#999}
.nav-slots{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:1.5rem}
.nav-slot{font-family:var(--mono);font-size:10px;padding:4px 10px;border-radius:3px;border:1px solid var(--border);color:var(--ink3);text-decoration:none;transition:all .15s;background:#fff}
.nav-slot:hover,.nav-slot.active{background:var(--ink);color:#fff;border-color:var(--ink)}
@media(max-width:560px){.ni{grid-template-columns:1fr}.ni-actions{flex-direction:row;align-items:center}}
</style>
</head>
<body>
<div class="topbar">
  <a class="topbar-brand" href="{{ base_url }}">MARKET INTELLIGENCE</a>
  <div class="topbar-right" id="live-time">ICT</div>
</div>

<div class="hero">
  <div class="hero-slot">{{ slot.icon }} {{ slot.label | upper }} · {{ slot.time }} ICT</div>
  <div class="hero-title">{{ slot.desc }}</div>
  <div class="hero-meta">
    <div class="hero-meta-item">📅 <span>{{ date_th }}</span></div>
    <div class="hero-meta-item">🕐 <span>{{ generated_at }}</span></div>
    <div class="hero-meta-item">📰 <span>{{ articles|length }} ข่าว</span></div>
  </div>
</div>

{% if market_data %}
<div class="ticker-bar">
  {% for name, d in market_data.items() %}
  <div class="tk">
    <span class="tk-n">{{ name }}</span>
    <span class="tk-v">{{ d.price }}</span>
    <span class="tk-c {% if d.chg > 0 %}up{% elif d.chg < 0 %}down{% else %}flat{% endif %}">
      {{ '+' if d.chg > 0 else '' }}{{ d.chg }}%
    </span>
  </div>
  {% endfor %}
</div>
{% endif %}

<div class="wrap">

  <!-- Slot navigation -->
  <div class="nav-slots">
    {% for key, s in all_slots.items() %}
    <a class="nav-slot {% if key == slot_key %}active{% endif %}"
       href="{{ base_url }}/{{ key }}_{{ date_str }}.html">
      {{ s.icon }} {{ s.label }}
    </a>
    {% endfor %}
  </div>

  <!-- AI Synthesis -->
  <div class="synth">
    <div class="synth-label">🤖 AI ANALYSIS — {{ slot.label | upper }}</div>
    <div class="synth-text">{{ ai_summary }}</div>
    <div class="chips">
      {% for chip in chips %}<div class="chip">{{ chip }}</div>{% endfor %}
    </div>
  </div>

  <!-- News Articles -->
  <div class="sh">
    <div class="sh-icon">{{ slot.icon }}</div>
    <div class="sh-title">ข่าวสำคัญ — {{ slot.label }}</div>
    <div class="sh-sub">{{ generated_at }}</div>
  </div>

  <div class="news-list">
    {% for a in articles %}
    <div class="ni">
      <div>
        <div class="ni-src">{{ a.source }}</div>
        <div class="ni-title">{{ a.title }}</div>
        <div class="ni-body">{{ a.body[:350] }}{% if a.body|length > 350 %}…{% endif %}</div>
        {% if a.ai_summary %}
        <div class="ni-ai">🤖 {{ a.ai_summary }}</div>
        {% endif %}
      </div>
      <div class="ni-actions">
        <div class="ni-time">{{ a.published[:16] if a.published else '' }}</div>
        <a class="ni-btn" href="{{ a.link }}" target="_blank" rel="noopener">อ่านเต็ม →</a>
      </div>
    </div>
    {% endfor %}
  </div>

  <!-- Market Data Table -->
  {% if market_data %}
  <div class="sh">
    <div class="sh-icon">📊</div>
    <div class="sh-title">ตลาดโลก — ข้อมูลล่าสุด</div>
  </div>
  <table class="dt">
    <thead>
      <tr><th>สินทรัพย์</th><th>ราคา</th><th>เปลี่ยนแปลง</th></tr>
    </thead>
    <tbody>
      {% for name, d in market_data.items() %}
      <tr>
        <td class="td-n">{{ name }}</td>
        <td class="td-v">{{ d.price }}</td>
        <td class="td-v {% if d.chg > 0 %}up{% elif d.chg < 0 %}down{% else %}flat{% endif %}">
          {{ '+' if d.chg > 0 else '' }}{{ d.chg }}%
        </td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
  {% endif %}

</div>

<div class="share-bar">
  <div class="share-label">แชร์รายงานนี้</div>
  <div style="display:flex;gap:8px">
    <button class="share-btn copy" id="copy-btn" onclick="copyLink()">Copy link</button>
    <button class="share-btn line" onclick="shareToLine()">Share LINE</button>
  </div>
</div>

<div class="footer">
  <strong>Market Intelligence Bot</strong> · Powered by Claude AI · {{ generated_at }}<br>
  ข้อมูลเพื่อประกอบการตัดสินใจเท่านั้น ไม่ใช่คำแนะนำการลงทุน<br>
  © Eastspring Asset Management (Thailand)
</div>

<script>
const PAGE_URL = "{{ page_url }}";
function updateTime(){
  const t=new Date().toLocaleTimeString('th-TH',{hour:'2-digit',minute:'2-digit',second:'2-digit'});
  const el=document.getElementById('live-time');
  if(el) el.textContent=t+' ICT';
}
updateTime(); setInterval(updateTime,1000);
function copyLink(){
  navigator.clipboard&&navigator.clipboard.writeText(PAGE_URL).then(()=>{
    const b=document.getElementById('copy-btn');
    b.textContent='Copied!'; setTimeout(()=>b.textContent='Copy link',2000);
  });
}
function shareToLine(){
  window.open('https://social-plugins.line.me/lineit/share?url='+encodeURIComponent(PAGE_URL),'_blank');
}
</script>
</body>
</html>"""

def generate_html(slot_key: str, articles: list[dict], market: dict, ai_summary: str) -> str:
    slot = SLOTS[slot_key]
    dt = now_th()
    date_str = dt.strftime("%Y-%m-%d")
    filename = f"{slot_key}_{date_str}.html"
    page_url = f"{BASE_URL}/{filename}"

    # per-article AI summary (concise)
    client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)
    for a in articles:
        try:
            r = client.messages.create(
                model="claude-sonnet-4-20250514", max_tokens=120,
                messages=[{"role": "user", "content":
                    f"สรุปข่าวนี้ 1 ประโยคสำหรับนักลงทุน เน้น impact:\n{a['title']}\n{a['body'][:400]}"}]
            )
            a["ai_summary"] = r.content[0].text.strip()
        except:
            a["ai_summary"] = ""
        time.sleep(0.3)

    # chips from ai summary keywords
    chips_map = {
        "morning":  ["MORNING CALL", "GLOBAL OUTLOOK", "SET PREVIEW"],
        "midday":   ["MIDDAY UPDATE", "TH NEWS", "SET MID-DAY"],
        "th_close": ["TH CLOSE", "SET RECAP", "US PREVIEW"],
        "us_open":  ["US OPEN", "MACRO DATA", "EM IMPACT"],
        "us_close": ["US CLOSE", "RAW DATA", "→ MORNING SYNTHESIS"],
    }

    env = Environment()
    tmpl = env.from_string(HTML_TEMPLATE)
    html = tmpl.render(
        slot=slot, slot_key=slot_key, all_slots=SLOTS,
        articles=articles, market_data=market,
        ai_summary=ai_summary,
        chips=chips_map.get(slot_key, []),
        date_th=dt.strftime("%d %B %Y"),
        date_str=date_str,
        generated_at=dt.strftime("%H:%M น."),
        base_url=BASE_URL,
        page_url=page_url,
    )

    out_path = OUTPUT_DIR / filename
    out_path.write_text(html, encoding="utf-8")
    log.info(f"HTML saved → {out_path}")
    return page_url

# ─────────────────── LINE PUSH ────────────────────────────────
def send_line(messages: list[dict]):
    resp = requests.post(
        "https://api.line.me/v2/bot/message/push",
        headers={"Authorization": f"Bearer {LINE_TOKEN}", "Content-Type": "application/json"},
        json={"to": LINE_TARGET, "messages": messages},
        timeout=15,
    )
    if resp.status_code == 200:
        log.info("LINE push OK")
    else:
        log.error(f"LINE push failed {resp.status_code}: {resp.text}")

def build_flex(slot_key: str, articles: list[dict], ai_summary: str, page_url: str) -> dict:
    slot = SLOTS[slot_key]
    dt = now_th()
    headlines = "\n".join([f"· {a['title'][:55]}{'…' if len(a['title'])>55 else ''}" for a in articles[:3]])

    return {
        "type": "flex",
        "altText": f"{slot['icon']} {slot['label']} — {dt.strftime('%H:%M')} · {articles[0]['title'][:40] if articles else ''}",
        "contents": {
            "type": "bubble",
            "size": "kilo",
            "header": {
                "type": "box", "layout": "vertical",
                "backgroundColor": slot["color"],
                "paddingAll": "12px",
                "contents": [
                    {"type": "text", "text": f"{slot['icon']}  {slot['label']}",
                     "size": "sm", "weight": "bold", "color": "#FFFFFF"},
                    {"type": "text", "text": dt.strftime("%a %d %b %Y · %H:%M ICT"),
                     "size": "xxs", "color": "rgba(255,255,255,0.7)", "margin": "xs"},
                ]
            },
            "body": {
                "type": "box", "layout": "vertical", "spacing": "sm", "paddingAll": "12px",
                "contents": [
                    {"type": "text", "text": "🤖 AI Summary", "size": "xxs",
                     "color": "#888888", "weight": "bold"},
                    {"type": "text", "text": ai_summary[:200] + ("…" if len(ai_summary) > 200 else ""),
                     "size": "xs", "wrap": True, "color": "#333333", "margin": "xs"},
                    {"type": "separator", "margin": "sm"},
                    {"type": "text", "text": "ข่าวสำคัญ", "size": "xxs",
                     "color": "#888888", "weight": "bold", "margin": "sm"},
                    {"type": "text", "text": headlines, "size": "xxs",
                     "wrap": True, "color": "#555555"},
                ]
            },
            "footer": {
                "type": "box", "layout": "vertical", "spacing": "xs", "paddingAll": "10px",
                "contents": [
                    {
                        "type": "button",
                        "action": {"type": "uri", "label": "📖 ดูรายงานเต็ม", "uri": page_url},
                        "style": "primary", "height": "sm",
                        "color": slot["color"],
                    },
                    {
                        "type": "button",
                        "action": {"type": "uri", "label": "🔗 Copy link", "uri": page_url},
                        "style": "secondary", "height": "sm",
                    },
                ]
            }
        }
    }

# ─────────────────── SLOT RUNNERS ─────────────────────────────
def run_slot(slot_key: str):
    slot = SLOTS[slot_key]
    log.info(f"=== Running slot: {slot['label']} ===")

    articles = fetch_news(slot_key)
    if not articles:
        log.info(f"No new articles for {slot_key}")
        send_line([{"type": "text", "text": f"{slot['icon']} {slot['label']}\n\nไม่มีข่าวใหม่ในรอบนี้"}])
        return

    market = fetch_market_data()
    ai_summary = ai_summarize(slot_key, articles, market)
    page_url = generate_html(slot_key, articles, market, ai_summary)

    flex_msg = build_flex(slot_key, articles, ai_summary, page_url)
    send_line([flex_msg])

    seen = load_seen()
    seen.update(a["uid"] for a in articles)
    save_seen(seen)
    log.info(f"Slot {slot_key} done — {len(articles)} articles, page: {page_url}")

# ─────────────────── SCHEDULER ────────────────────────────────
def setup_schedule():
    schedule.every().day.at("07:00").do(run_slot, "morning")
    schedule.every().day.at("12:30").do(run_slot, "midday")
    schedule.every().day.at("17:30").do(run_slot, "th_close")
    schedule.every().day.at("21:30").do(run_slot, "us_open")
    schedule.every().day.at("04:30").do(run_slot, "us_close")
    log.info("Schedule set: 07:00 | 12:30 | 17:30 | 21:30 | 04:30 ICT")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--slot", default=None,
                        help="Run slot now: morning|midday|th_close|us_open|us_close|all")
    args = parser.parse_args()

    if args.slot:
        if args.slot == "all":
            for key in SLOTS:
                run_slot(key)
        elif args.slot in SLOTS:
            run_slot(args.slot)
        else:
            print(f"Unknown slot: {args.slot}. Choose from: {list(SLOTS.keys())}")
        return

    setup_schedule()
    log.info("Bot running... Ctrl+C to stop")
    while True:
        schedule.run_pending()
        time.sleep(30)

if __name__ == "__main__":
    main()
