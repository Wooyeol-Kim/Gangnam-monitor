"""텔레그램으로 휴대폰 알림 보내기 + 매일 아침 매물동향 요약."""
import html
import json
import logging
import os
from datetime import date, timedelta

import requests

from .db import DB
from .naver import article_url
from .util import area_group, diag, fmt_price, highlights

log = logging.getLogger(__name__)

# 즉시 알림 대상. 'new'(일반 신규매물)는 너무 많아서 아침 요약에만 넣음
INSTANT = {"urgent", "price_drop", "gone", "trade", "cancel"}
ICON = {"urgent": "🔥 급매", "price_drop": "📉 가격인하", "gone": "✅ 매물 내려감(거래완료 추정)",
        "trade": "🧾 실거래 신고", "cancel": "↩️ 거래 해제", "new": "🆕 신규", "relisted": "🔁 재등록"}


def send_telegram(text: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("---- [텔레그램 미설정: 콘솔 출력] ----\n" + text)
        return True
    for chunk in _chunks(text, 3800):
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data={
            "chat_id": chat, "text": chunk, "parse_mode": "HTML", "disable_web_page_preview": "true",
        }, timeout=20)
        if not r.ok:
            log.error("텔레그램 전송 실패: %s %s", r.status_code, r.text[:200])
            diag(f"텔레그램 전송 실패 HTTP {r.status_code}: {r.json().get('description', '') if r.headers.get('content-type','').startswith('application/json') else ''}", "warning")
            return False
        diag("텔레그램 전송 성공")
    return True


def _chunks(text, n):
    lines, buf = text.split("\n"), ""
    for ln in lines:
        if len(buf) + len(ln) + 1 > n:
            yield buf
            buf = ""
        buf += ln + "\n"
    if buf.strip():
        yield buf


def _cname(db: DB, cno):
    r = db.one("SELECT name, gu, dong FROM complexes WHERE complex_no=?", (cno,))
    return (f"{r['name']} ({r['gu']} {r['dong']})" if r else cno), (r["name"] if r else cno)


HL_KEYS: list = []


def _hl_line(db: DB, article_no) -> str:
    r = db.one("SELECT description, tags FROM listings WHERE article_no=?", (article_no,))
    if not r:
        return ""
    hl = highlights(f"{r['description']} {r['tags']}", HL_KEYS)
    return f"\n⚠️ <b>{' · '.join(hl)}</b> 언급: {html.escape((r['description'] or '')[:60])}" if hl else ""


def format_event(db: DB, e) -> str:
    p = json.loads(e["payload"])
    full, _ = _cname(db, e["complex_no"])
    area = f"전용 {p.get('area'):.1f}㎡" if p.get("area") else ""
    floor = f"{p.get('floor')}층" if p.get("floor") else ""
    head = f"<b>{ICON.get(e['type'], e['type'])}</b> {html.escape(full)}"
    t = e["type"]
    if t == "urgent":
        body = f"{area} {floor} <b>{fmt_price(p['price'])}</b>\n사유: {html.escape(p['reason'])}"
        if p.get("listing_median"):
            body += f"\n같은평형 호가중위 {fmt_price(p['listing_median'])}"
        if p.get("trade_median"):
            body += f" · 최근실거래중위 {fmt_price(p['trade_median'])}({p['trade_n']}건)"
    elif t == "price_drop":
        diff = p["old"] - p["new"]
        body = f"{area} {floor} {fmt_price(p['old'])} → <b>{fmt_price(p['new'])}</b> (-{fmt_price(diff)})"
        if p.get("first") and p["first"] != p["old"]:
            body += f"\n최초호가 {fmt_price(p['first'])}"
    elif t == "gone":
        body = f"{area} {floor} {fmt_price(p['price'])} · 등록 {p.get('days') or 0}일 만에 내려감"
    elif t == "trade":
        body = f"{area} {floor} <b>{fmt_price(p['price'])}</b> · 계약일 {p['deal_date']}"
        if p.get("prev_price"):
            d = p["price"] - p["prev_price"]
            sign = "+" if d >= 0 else "-"
            body += f"\n직전 {fmt_price(p['prev_price'])}({p['prev_date']}) 대비 {sign}{fmt_price(abs(d))}"
        if p.get("dealing_type"):
            body += f" · {p['dealing_type']}"
    elif t == "cancel":
        body = f"{area} {floor} {fmt_price(p['price'])} · 계약일 {p['deal_date']} 거래 해제"
    else:
        body = f"{area} {floor} {fmt_price(p.get('price'))}"
    link = ""
    if t in ("urgent", "price_drop", "new", "relisted", "gone"):
        body += _hl_line(db, e["ref"])
    if t in ("urgent", "price_drop", "new", "relisted"):
        link = f'\n<a href="{article_url(e["ref"], e["complex_no"])}">네이버에서 보기</a>'
    return f"{head}\n{body}{link}"


def flush_instant(db: DB, cfg=None) -> int:
    if cfg:
        HL_KEYS[:] = cfg["urgent"].get("highlight_keywords", [])
    events = db.q("SELECT * FROM events WHERE notified=0 AND type IN (%s) ORDER BY id"
                  % ",".join("?" * len(INSTANT)), tuple(INSTANT))
    if not events:
        return 0
    # 급매 > 가격인하 > 실거래 > 해제 > 내려감 순으로 묶어 한 번에
    order = ["urgent", "price_drop", "trade", "cancel", "gone"]
    events = sorted(events, key=lambda e: (order.index(e["type"]), e["id"]))
    text = "\n\n".join(format_event(db, e) for e in events)
    if send_telegram(text):
        db.x("UPDATE events SET notified=1 WHERE id IN (%s)" % ",".join(str(e["id"]) for e in events))
    return len(events)


def _discount(reason: str) -> float:
    import re
    nums = [float(x) for x in re.findall(r"-(\d+(?:\.\d+)?)%", reason or "")]
    return max(nums) if nums else 0.0


def daily_report(db: DB, cfg) -> str:
    HL_KEYS[:] = cfg["urgent"].get("highlight_keywords", [])
    today = date.today()
    week_ago = (today - timedelta(days=7)).isoformat()
    since = (today - timedelta(days=1)).isoformat()
    cnt = {r["type"]: r["n"] for r in db.q(
        "SELECT type, COUNT(*) n FROM events WHERE ts>=? GROUP BY type", (since,))}
    lines = [f"<b>📊 강남3구(+관심단지) 매물동향 {today.isoformat()}</b>",
             f"(500세대↑ · 전용{cfg['target'].get('min_area_excl', 0):.0f}~{cfg['target']['max_area_excl']:.0f}㎡ · "
             f"{fmt_price(cfg['target']['max_price'])}↓ · 중복등록 제외)",
             f"지난 24시간: 신규 {cnt.get('new', 0)} · 급매 {cnt.get('urgent', 0)} · 가격인하 {cnt.get('price_drop', 0)}"
             f" · 내려감 {cnt.get('gone', 0)} · 실거래 {cnt.get('trade', 0)} · 해제 {cnt.get('cancel', 0)}", ""]
    t = cfg["target"]
    gus = list(t["gu"]) + [e["gu"] for e in cfg.get("extra_complexes") or [] if e["gu"] not in t["gu"]]
    for gu in dict.fromkeys(gus):
        r = db.one("""SELECT COUNT(DISTINCT l.complex_no||'|'||CAST(l.area_excl AS INT)||'|'||IFNULL(l.floor,'')||'|'||l.price) n,
                             COUNT(DISTINCT CASE WHEN l.in_scope=1 THEN l.complex_no||'|'||CAST(l.area_excl AS INT)||'|'||IFNULL(l.floor,'')||'|'||l.price END) s
                      FROM listings l JOIN complexes c USING(complex_no)
                      WHERE c.gu=? AND l.status='active' AND l.area_excl<=? AND c.households>=?""",
                   (gu, t["max_area_excl"], t["min_households"]))
        prev = db.one("""SELECT SUM(cnt) n FROM snapshots s JOIN complexes c USING(complex_no)
                         WHERE c.gu=? AND s.snap_date=? AND c.households>=?""",
                      (gu, week_ago, t["min_households"]))["n"]
        trend = ""
        if prev:
            d = r["n"] - prev
            trend = f" (1주 전 {prev}건, {'+' if d >= 0 else ''}{d})"
        lines.append(f"• {gu}: 85㎡↓ 매물 {r['n']}건{trend} · 그중 조건 충족 {r['s'] or 0}건")
    urg, seen = [], set()
    for r in db.q("""SELECT l.*, c.name FROM listings l JOIN complexes c USING(complex_no)
                     WHERE l.status='active' AND l.in_scope=1 AND l.urgent_reason IS NOT NULL
                     ORDER BY l.price"""):
        k = (r["complex_no"], area_group(r["area_excl"]), r["floor"], r["price"])
        if k not in seen:
            seen.add(k)
            urg.append(r)
    urg.sort(key=lambda r: _discount(r["urgent_reason"]), reverse=True)
    urg = urg[:15]
    if urg:
        lines += ["", "<b>현재 급매 후보</b>"]
        for r in urg:
            hl = highlights(f"{r['description']} {r['tags']}", HL_KEYS)
            lines.append(f"• {html.escape(r['name'])} {area_group(r['area_excl'])}㎡ {r['floor']}층 "
                         f"<b>{fmt_price(r['price'])}</b> - {html.escape(r['urgent_reason'])}"
                         + (f" · ⚠️<b>{'/'.join(hl)}</b>" if hl else ""))
    tr = db.q("""SELECT t.*, c.name FROM trades t JOIN complexes c USING(complex_no)
                 WHERE t.cancelled=0 AND t.trade_key IN (SELECT ref FROM events WHERE type='trade' AND ts>=?)
                 ORDER BY t.deal_date DESC LIMIT 15""", (since,))
    if tr:
        lines += ["", "<b>새로 신고된 실거래</b>"]
        for r in tr:
            lines.append(f"• {html.escape(r['name'])} {area_group(r['area_excl'])}㎡ {r['floor']}층 "
                         f"{fmt_price(r['price'])} ({r['deal_date']})")
    return "\n".join(lines)


def send_document(path: str, caption: str = "") -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print(f"[텔레그램 미설정] 파일: {path}")
        return True
    with open(path, "rb") as f:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendDocument",
                          data={"chat_id": chat, "caption": caption}, files={"document": f}, timeout=60)
    if not r.ok:
        log.error("파일 전송 실패: %s %s", r.status_code, r.text[:200])
    return r.ok
