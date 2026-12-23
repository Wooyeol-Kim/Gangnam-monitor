"""휴대폰에서 보기 좋은 한 장짜리 HTML 대시보드 생성 (인터넷 연결 없이 열림)."""
import html
import json
import os
from datetime import date, timedelta

from .db import DB, now
from .naver import article_url
from .util import highlights

TEMPLATE = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>강남3구 급매 모니터</title>
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="급매모니터"><meta name="theme-color" content="#1b1f24">
<meta name="robots" content="noindex">
<style>
:root{--bg:#f6f7f9;--card:#fff;--fg:#1b1f24;--mut:#6b7280;--acc:#d9480f;--ok:#2b8a3e;--line:#e5e7eb}
@media(prefers-color-scheme:dark){:root{--bg:#111418;--card:#1b2027;--fg:#e8eaed;--mut:#9aa3ad;--line:#2b323b}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 -apple-system,system-ui,"Apple SD Gothic Neo",sans-serif;background:var(--bg);color:var(--fg)}
header{position:sticky;top:0;background:var(--bg);padding:12px 14px 6px;z-index:2;border-bottom:1px solid var(--line)}
h1{font-size:18px;margin:0}small{color:var(--mut)}
nav{display:flex;gap:6px;margin-top:8px;overflow-x:auto}
nav button,select{border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:16px;padding:6px 12px;font-size:14px;white-space:nowrap}
nav button.on{background:var(--fg);color:var(--bg)}
main{padding:10px 12px 40px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin:8px 0}
.t{font-weight:600}.p{font-size:17px;font-weight:700}.r{color:var(--acc);font-size:13px}.m{color:var(--mut);font-size:13px}
.row{display:flex;justify-content:space-between;gap:8px;align-items:baseline}a{color:inherit}
.tag{display:inline-block;font-size:12px;padding:1px 6px;border-radius:6px;background:var(--line);margin-right:4px}
.filters{display:flex;gap:6px;margin:6px 0;flex-wrap:wrap}.pk{display:inline-block;margin:3px 0;padding:2px 8px;border-radius:6px;font-size:13px;background:var(--line)}.pk.d1{background:#ffe3e3;color:#c92a2a;font-weight:700}.pk.d2{background:#c92a2a;color:#fff;font-weight:700}.hl{display:inline-block;margin:3px 0;padding:2px 8px;border-radius:6px;background:#fff3bf;color:#8a5a00;font-weight:700;font-size:13px}
#lock{padding:40px 20px;text-align:center}#lock input{font-size:17px;padding:10px;border-radius:10px;border:1px solid var(--line);width:80%;max-width:280px}
#lock button{margin-top:10px;font-size:16px;padding:10px 24px;border-radius:10px;border:0;background:var(--fg);color:var(--bg)}
</style></head><body>
<header><h1>강남3구 급매 모니터</h1><small>갱신 __UPDATED__ · 500세대↑ · 전용85㎡↓ · 가격조건 적용</small>
<nav id="tabs"><button data-t="urgent" class="on">급매</button><button data-t="events">최근 변동</button>
<button data-t="listings">전체 매물</button><button data-t="loan">대출·근저당</button><button data-t="trades">실거래</button></nav></header>
<div id="lock" hidden><p>비밀번호를 입력하세요</p><input id="pw" type="password" autocomplete="current-password"><br><button id="go">열기</button><p id="err" class="m"></p></div>
<main hidden><div class="filters"><select id="gu"><option value="">전체 구</option><option>강남구</option><option>서초구</option><option>송파구</option><option>강동구</option></select>
<select id="area"><option value="">전체 평형</option><option value="0-50">~50㎡</option><option value="50-65">59㎡대</option><option value="65-80">74㎡대</option><option value="80-86">84㎡대</option></select>
<select id="sort"><option value="">기본 순서</option><option value="pk">최고가 대비 낙폭순</option></select></div>
<div id="st" class="m"></div><div id="list"></div></main>
<script>
let D=null,tab="urgent";
const fp=m=>{if(m==null)return"-";const e=Math.floor(m/10000),r=m%10000;return e?(r?`${e}억 ${r.toLocaleString()}`:`${e}억`):r.toLocaleString()};
const ok=x=>{const g=document.getElementById("gu").value,a=document.getElementById("area").value;
 if(g&&x.gu!==g)return false;if(a){const[lo,hi]=a.split("-").map(Number);if(!(x.area>=lo&&x.area<hi))return false}return true};
const PK=x=>{if(!x.pk)return"";const[p,m,d]=x.pk,w=`(${fp(m)}, ${d.slice(2,4)}.${d.slice(5,7)})`;
 return p>=0?`<div><span class="pk">최고 실거래가 이상 ${w}</span></div>`:`<div><span class="pk ${p<=-20?"d2":p<=-10?"d1":""}">최고 실거래가 대비 ▼${Math.abs(p).toFixed(1)}% ${w}</span></div>`};
const S=a=>document.getElementById("sort").value==="pk"?[...a].sort((x,y)=>(x.pk?x.pk[0]:999)-(y.pk?y.pk[0]:999)):a;
const L=x=>`<div class="card"><div class="row"><span class="t">${x.name}</span><span class="p">${fp(x.price)}</span></div>
<div class="m">${x.gu} ${x.dong} · 전용 ${x.area.toFixed(1)}㎡ · ${x.floor||"-"}층 · ${x.dir||""}</div>
${PK(x)}${x.urgent?`<div class="r">🔥 ${x.urgent}</div>`:""}${x.hl?`<div class="hl">⚠️ ${x.hl} 언급</div>`:""}${x.first&&x.first!==x.price?`<div class="m">최초호가 ${fp(x.first)}</div>`:""}
<div class="m">${x.desc||""}</div><div class="m">등록 ${x.since} · <a href="${x.url}">네이버</a></div></div>`;
const E=x=>`<div class="card"><div class="row"><span class="t"><span class="tag">${x.label}</span>${x.name}</span><span class="m">${x.ts}</span></div>
<div>${x.text}</div></div>`;
const T=x=>`<div class="card"><div class="row"><span class="t">${x.name}</span><span class="p">${fp(x.price)}</span></div>
<div class="m">${x.gu} ${x.dong} · 전용 ${x.area.toFixed(1)}㎡ · ${x.floor}층 · 계약 ${x.date}${x.cancel?" · <b>해제</b>":""}</div></div>`;
function draw(){const el=document.getElementById("list");let h="";
 if(tab==="urgent")h=S(D.listings.filter(x=>x.urgent&&ok(x))).map(L).join("")||"<p class=m>현재 급매 후보 없음</p>";
 if(tab==="listings")h=S(D.listings.filter(ok)).map(L).join("");
 if(tab==="loan")h=S(D.listings.filter(x=>x.hl&&ok(x))).map(L).join("")||"<p class=m>해당 매물 없음</p>";
 if(tab==="events")h=D.events.filter(ok).map(E).join("")||"<p class=m>최근 변동 없음</p>";
 if(tab==="trades")h=D.trades.filter(ok).map(T).join("");el.innerHTML=h}
document.getElementById("tabs").onclick=e=>{if(!e.target.dataset.t)return;tab=e.target.dataset.t;
 document.querySelectorAll("nav button").forEach(b=>b.classList.toggle("on",b===e.target));draw()};
document.getElementById("gu").onchange=draw;document.getElementById("area").onchange=draw;document.getElementById("sort").onchange=draw;
function show(d){D=d;const s=d.status||{};
 document.getElementById("st").innerHTML=`매물 확인 ${s.poll?s.poll.slice(5,16).replace("T"," "):"-"} · 실거래 확인 ${s.trades?s.trades.slice(5,16).replace("T"," "):"-"}`+
 (s.fail?` · <b style="color:var(--acc)">네이버 조회 실패 ${s.fail}회 연속</b>`:"");document.getElementById("lock").hidden=true;document.querySelector("main").hidden=false;draw()}
const B64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
async function unlock(pw,E){const k0=await crypto.subtle.importKey("raw",new TextEncoder().encode(pw),"PBKDF2",false,["deriveKey"]);
 const k=await crypto.subtle.deriveKey({name:"PBKDF2",salt:B64(E.salt),iterations:E.iter,hash:"SHA-256"},k0,{name:"AES-GCM",length:256},false,["decrypt"]);
 const pt=await crypto.subtle.decrypt({name:"AES-GCM",iv:B64(E.iv)},k,B64(E.ct));return JSON.parse(new TextDecoder().decode(pt))}
const BOOT=__BOOT__;
if(BOOT.plain)show(BOOT.plain);else{const L=document.getElementById("lock");L.hidden=false;
 const tryPw=async(pw,save)=>{try{const d=await unlock(pw,BOOT.enc);if(save)localStorage.setItem("gm_pw",pw);show(d)}
  catch(e){localStorage.removeItem("gm_pw");if(save)document.getElementById("err").textContent="비밀번호가 틀렸어요"}};
 const saved=localStorage.getItem("gm_pw");if(saved)tryPw(saved,false);
 document.getElementById("go").onclick=()=>tryPw(document.getElementById("pw").value,true);
 document.getElementById("pw").onkeydown=e=>{if(e.key==="Enter")document.getElementById("go").click()}}
</script></body></html>"""

LABEL = {"urgent": "급매", "price_drop": "가격인하", "gone": "내려감", "trade": "실거래",
         "cancel": "해제", "new": "신규", "relisted": "재등록"}


def encrypt(text: str, password: str, iterations=200_000) -> dict:
    """브라우저 WebCrypto(PBKDF2-SHA256 + AES-GCM)로 풀 수 있게 암호화. 공개 웹에 올려도 비밀번호 없이는 못 봄."""
    import base64
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(hashes.SHA256(), 32, salt, iterations).derive(password.encode())
    ct = AESGCM(key).encrypt(iv, text.encode(), None)
    b = lambda x: base64.b64encode(x).decode()
    return {"salt": b(salt), "iv": b(iv), "ct": b(ct), "iter": iterations}


def build(db: DB, cfg, path: str | None = None, password: str | None = None) -> str:
    from .notify import format_event
    import re

    from .core import peak_prices, vs_peak
    t = cfg["target"]
    peaks = peak_prices(db)
    listings = [{
        "pk": vs_peak(peaks, r["complex_no"], r["area_excl"], r["price"]),
        "name": html.escape(r["name"] or ""), "gu": r["gu"], "dong": r["dong"], "area": r["area_excl"] or 0, "floor": r["floor"],
        "dir": r["direction"], "price": r["price"], "first": r["first_price"], "urgent": r["urgent_reason"],
        "desc": html.escape((r["description"] or "")[:80]),
        "hl": "/".join(highlights(f"{r['description']} {r['tags']}", cfg["urgent"].get("highlight_keywords", []))), "since": (r["first_seen"] or "")[:10],
        "url": article_url(r["article_no"], r["complex_no"]),
    } for r in db.q("""SELECT l.*, c.name, c.gu, c.dong FROM listings l JOIN complexes c USING(complex_no)
                      WHERE l.status='active' AND l.in_scope=1 AND c.households>=?
                      ORDER BY (l.urgent_reason IS NULL), l.price""", (t["min_households"],))]
    since = (date.today() - timedelta(days=7)).isoformat()
    events = []
    for e in db.q("""SELECT e.*, c.name, c.gu, c.dong FROM events e JOIN complexes c USING(complex_no)
                     WHERE e.ts>=? AND e.type<>'gone_false' ORDER BY e.id DESC LIMIT 400""", (since,)):
        p = json.loads(e["payload"])
        body = format_event(db, e).split("\n", 1)[-1]
        events.append({"name": html.escape(e["name"] or ""), "gu": e["gu"], "area": p.get("area") or 0, "label": LABEL.get(e["type"]),
                       "ts": e["ts"][5:16].replace("T", " "), "text": re.sub(r"\n", "<br>", body)})
    trades = [{
        "name": html.escape(r["name"] or ""), "gu": r["gu"], "dong": r["dong"], "area": r["area_excl"], "floor": r["floor"],
        "price": r["price"], "date": r["deal_date"], "cancel": r["cancelled"],
    } for r in db.q("""SELECT t.*, c.name FROM trades t JOIN complexes c USING(complex_no)
                      WHERE t.area_excl BETWEEN ? AND ? AND t.price<=?
                      ORDER BY t.deal_date DESC LIMIT 300""",
                   (t.get("min_area_excl", 0), t["max_area_excl"], t["max_price"]))]
    status = {"poll": db.get_kv("last_poll_ok"), "trades": db.get_kv("last_trades_ok"),
              "fail": int(db.get_kv("naver_fail_streak", 0) or 0)}
    data = json.dumps({"listings": listings, "events": events, "trades": trades, "status": status},
                      ensure_ascii=False)
    pw = password if password is not None else os.environ.get("DASHBOARD_PASSWORD")
    boot = json.dumps({"enc": encrypt(data, pw)}) if pw else '{"plain":' + data + "}"
    out = TEMPLATE.replace("__BOOT__", boot.replace("</", "<\\/")).replace("__UPDATED__", now()[:16].replace("T", " "))
    path = path or cfg["dashboard_path"]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(out)
    return path
