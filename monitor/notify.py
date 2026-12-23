"""텔레그램으로 휴대폰 알림 보내기 + 매일 아침 매물동향 요약."""
import html
import json
import logging
import os
from datetime import date, datetime, timedelta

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
        body = f"{area} {floor} {fmt_price(p['price'])} · 등록 {p.get('days') or 0}일째 내려감"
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


def sp(man) -> str:
    """짧은 가격: 169000 -> '16.9억', 163500 -> '16.35억', 8500 -> '8,500만'"""
    if man is None:
        return "-"
    if man < 10000:
        return f"{man:,}만"
    return f"{man / 10000:.2f}".rstrip("0").rstrip(".") + "억"


def sd(man) -> str:
    """가격 차이: 9000 -> '9천', 12000 -> '1.2억'"""
    man = abs(int(man))
    if man >= 10000:
        return sp(man)
    return f"{man / 1000:.1f}".rstrip("0").rstrip(".") + "천" if man >= 1000 else f"{man}만"


def fl(floor) -> str:
    f = str(floor or "-").split("/")[0]
    return f"{f}층"


def short_reason(reason) -> str:
    import re
    r = (reason or "").replace("최근실거래 대비 ", "실거래比 ").replace("호가중위 대비 ", "호가比 ")
    return re.sub(r"키워드:(\S+)", lambda m: "'" + m.group(1) + "'", r)


def peak_text(v) -> str:
    """최고 실거래가 대비 표시. 10% 이상 낮으면 🔻 굵게, 20% 이상이면 🔻🔻"""
    if not v:
        return ""
    pct, peak, d = v
    when = f"{d[2:4]}.{d[5:7]}"
    if pct >= 0:
        return f"최고 실거래가 이상 <i>({sp(peak)}, {when})</i>"
    body = f"최고가比 {pct:.1f}%"
    if pct <= -10:
        body = f"{'🔻🔻' if pct <= -20 else '🔻'} <b>{body}</b>"
    return f"{body} <i>({sp(peak)}, {when})</i>"


RANK = {"urgent": 0, "price_drop": 1, "trade": 2, "cancel": 3, "gone": 4}


def build_digest(db: DB, events) -> str:
    """즉시 알림을 단지별로 묶고, 같은 매물(같은 집)의 여러 소식은 한 줄로 합친다."""
    from .core import peak_prices, unit_key
    peaks = peak_prices(db)
    items = {}   # key -> dict
    for e in events:
        p = json.loads(e["payload"])
        if e["type"] in ("trade", "cancel"):
            key = ("T", e["ref"], e["type"])
        else:
            key = ("L", unit_key(e["complex_no"], p.get("area"), p.get("floor"), p.get("price") or p.get("new")))
        it = items.setdefault(key, {"cno": e["complex_no"], "types": set(), "p": {}, "ref": e["ref"]})
        it["types"].add(e["type"])
        it["p"].setdefault(e["type"], p)
    groups = {}
    for it in items.values():
        it["rank"] = min(RANK[t] for t in it["types"])
        groups.setdefault(it["cno"], []).append(it)
    counts = {}
    for it in items.values():
        for t in it["types"]:
            counts[t] = counts.get(t, 0) + 1
    label = {"urgent": "급매", "price_drop": "인하", "trade": "실거래", "cancel": "해제", "gone": "내려감"}
    head = "🔔 <b>새 소식</b> " + " · ".join(f"{label[t]} {counts[t]}" for t in RANK if counts.get(t))
    out = [head]
    for cno, its in sorted(groups.items(), key=lambda kv: (min(i["rank"] for i in kv[1]), kv[0])):
        r = db.one("SELECT name, gu, dong FROM complexes WHERE complex_no=?", (cno,))
        out.append("")
        out.append(f"🏢 <b>{html.escape(r['name'] if r else cno)}</b>  <i>{r['gu'] if r else ''} {r['dong'] if r else ''}</i>")
        n_gone = sum(i["types"] == {"gone"} for i in its)
        for it in sorted(its, key=lambda i: (i["rank"], (i["p"].get("urgent") or i["p"].get("price_drop") or
                                                        next(iter(i["p"].values()))).get("price") or 0)):
            if it["types"] == {"gone"} and n_gone > 3:
                continue
            out.append(_digest_line(db, it, peaks))
        if n_gone > 3:  # 내려간 매물이 많으면 평형별로 한 줄에
            by_a = {}
            for i in its:
                if i["types"] == {"gone"}:
                    p = i["p"]["gone"]
                    by_a.setdefault(area_group(p.get("area")), []).append(p["price"])
            parts = [f"{a}㎡ {len(v)}건({sp(min(v))}" + (f"~{sp(max(v))}" if max(v) > min(v) else "") + ")"
                     for a, v in sorted(by_a.items())]
            out.append(f" ✅ 내려감 {n_gone}건: " + ", ".join(parts))
    return "\n".join(out)


def _digest_line(db: DB, it, peaks) -> str:
    from .core import vs_peak
    t, P = it["types"], it["p"]
    any_p = next(iter(P.values()))
    area = f"{area_group(any_p.get('area'))}㎡" if any_p.get("area") else ""
    if "trade" in t or "cancel" in t:
        k = "trade" if "trade" in t else "cancel"
        p = P[k]
        dd = (p.get("deal_date") or "")[5:].replace("-", "/")
        if k == "cancel":
            return f" ↩️ {area} {fl(p.get('floor'))} {sp(p['price'])} 거래해제 <i>(계약 {dd})</i>"
        extra = ""
        if p.get("prev_price"):
            d = p["price"] - p["prev_price"]
            extra = f" · 직전 {sp(p['prev_price'])} {'▲' if d > 0 else '▼' if d < 0 else '='}{sd(d) if d else ''}"
        return f" 🧾 {area} {fl(p.get('floor'))} <b>{sp(p['price'])}</b> 계약 {dd}{extra}"
    icons = ("🔥" if "urgent" in t else "") + ("📉" if "price_drop" in t else "") + ("✅" if t == {"gone"} else "")
    if "gone" in t and len(t) == 1:
        p = P["gone"]
        days = p.get("days")
        listed = f", 등록 {days}일째" if days is not None else ""
        return f" ✅ {area} {fl(p.get('floor'))} {sp(p['price'])} 내려감 <i>(거래완료 추정{listed})</i>"
    p = P.get("urgent") or P.get("price_drop")
    price = p.get("price") or p.get("new")
    url = article_url(it["ref"], it["cno"])
    line = f" {icons} {area} {fl(p.get('floor'))} <a href=\"{url}\"><b>{sp(price)}</b></a>"
    if "price_drop" in t:
        d = P["price_drop"]
        line += f" <i>({sp(d['old'])}에서 ▼{sd(d['old'] - d['new'])})</i>"
    if "urgent" in t:
        line += f"  {html.escape(short_reason(P['urgent']['reason']), quote=False)}"
    pk = peak_text(vs_peak(peaks, it["cno"], p.get("area"), price))
    if pk:
        line += f"\n     {pk}"
    line += _hl_line_short(db, it["ref"])
    return line


def _hl_line_short(db: DB, article_no) -> str:
    r = db.one("SELECT description, tags FROM listings WHERE article_no=?", (article_no,))
    if not r:
        return ""
    hl = highlights(f"{r['description']} {r['tags']}", HL_KEYS)
    return f"\n     ⚠️ <b>{' · '.join(hl)}</b>" if hl else ""


def flush_instant(db: DB, cfg=None) -> int:
    if cfg:
        HL_KEYS[:] = cfg["urgent"].get("highlight_keywords", [])
    events = db.q("SELECT * FROM events WHERE notified=0 AND type IN (%s) ORDER BY id"
                  % ",".join("?" * len(INSTANT)), tuple(INSTANT))
    if not events:
        return 0
    if send_telegram(build_digest(db, events)):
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
    polled = db.get_kv("last_poll_ok")
    if polled and datetime.now() - datetime.fromisoformat(polled) > timedelta(hours=9):
        lines[-1] = (f"⚠️ <b>네이버 매물 조회가 멈춰 있어요.</b> 아래 매물 숫자는 "
                     f"{polled[5:16].replace('-', '/').replace('T', ' ')} 이전 기준이에요.")
        lines.append("")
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
        from .core import peak_prices, vs_peak
        peaks = peak_prices(db)
        lines += ["", "🔥 <b>현재 급매 후보</b> <i>(할인 큰 순)</i>"]
        by_c = {}
        for r in urg:
            by_c.setdefault(r["name"], []).append(r)
        for name, rs in by_c.items():
            lines.append(f"🏢 <b>{html.escape(name)}</b>")
            for r in rs:
                hl = highlights(f"{r['description']} {r['tags']}", HL_KEYS)
                url = article_url(r["article_no"], r["complex_no"])
                lines.append(f"   {area_group(r['area_excl'])}㎡ {fl(r['floor'])} "
                             f"<a href=\"{url}\"><b>{sp(r['price'])}</b></a>  {html.escape(short_reason(r['urgent_reason']), quote=False)}"
                             + (f" ⚠️<b>{'/'.join(hl)}</b>" if hl else ""))
                pk = peak_text(vs_peak(peaks, r["complex_no"], r["area_excl"], r["price"]))
                if pk:
                    lines.append(f"      {pk}")
    tr = db.q("""SELECT t.*, c.name FROM trades t JOIN complexes c USING(complex_no)
                 WHERE t.cancelled=0 AND t.trade_key IN (SELECT ref FROM events WHERE type='trade' AND ts>=?)
                 ORDER BY t.deal_date DESC LIMIT 15""", (since,))
    if tr:
        lines += ["", "🧾 <b>새로 신고된 실거래</b>"]
        for r in tr:
            lines.append(f"• {html.escape(r['name'])} {area_group(r['area_excl'])}㎡ {fl(r['floor'])} "
                         f"<b>{sp(r['price'])}</b> <i>(계약 {r['deal_date'][5:].replace('-', '/')})</i>")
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
