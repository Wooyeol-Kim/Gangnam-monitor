"""수집 결과를 DB에 반영하고 변화(신규/급매/가격인하/내려감/실거래/해제)를 이벤트로 남긴다."""
import difflib
import json
import logging
from datetime import date, datetime, timedelta

from .db import DB, now
from .util import area_group, median, normalize_name, parse_price

log = logging.getLogger(__name__)


# ---------------- 단지 ----------------
def upsert_complex(db: DB, c: dict, gu: str, dong: str):
    db.x(
        """INSERT INTO complexes (complex_no,name,gu,dong,cortar_no,households,approve_ymd,updated_at)
           VALUES (?,?,?,?,?,?,?,?)
           ON CONFLICT(complex_no) DO UPDATE SET name=excluded.name, gu=excluded.gu, dong=excluded.dong,
             households=excluded.households, approve_ymd=excluded.approve_ymd, updated_at=excluded.updated_at""",
        (str(c["complexNo"]), c.get("complexName"), gu, dong, c.get("cortarNo"),
         int(c.get("totalHouseholdCount") or 0), c.get("useApproveYmd"), now()),
    )


def is_excluded(c, cfg) -> bool:
    t = cfg["target"]
    if c["dong"] in set(t.get("exclude_dongs") or []):
        return True
    if any(k in (c["name"] or "") for k in t.get("exclude_name_keywords") or []):
        return True
    after = (t.get("exclude_dong_built_after") or {}).get(c["dong"])
    if after and (c["approve_ymd"] or "")[:8] >= str(after):
        return True
    return False


def target_complexes(db: DB, cfg) -> list:
    return [c for c in db.q("SELECT * FROM complexes WHERE households >= ? ORDER BY gu, name",
                            (cfg["target"]["min_households"],)) if not is_excluded(c, cfg)]


def apply_exclusions(db: DB, cfg):
    """제외한 단지의 매물은 대시보드·요약에서 빠지도록 상태를 'excluded'로"""
    ex = [c["complex_no"] for c in db.q("SELECT * FROM complexes") if is_excluded(c, cfg)]
    if ex:
        db.x(f"UPDATE listings SET status='excluded' WHERE status='active' AND complex_no IN "
             f"({','.join('?' * len(ex))})", ex)


# ---------------- 매물 ----------------
def _in_scope(price, area, cfg) -> bool:
    t = cfg["target"]
    return (price is not None and area is not None and price <= t["max_price"]
            and t.get("min_area_excl", 0) <= area <= t["max_area_excl"])


def unit_key(complex_no, area, floor, price):
    """같은 집을 여러 중개사가 올린 경우를 하나로 보기 위한 키"""
    return f"{complex_no}|{area_group(area)}|{floor}|{price}"


def _dup_active(db, complex_no, article_no, area, floor, price) -> bool:
    for r in db.q("SELECT area_excl FROM listings WHERE complex_no=? AND status='active' AND article_no<>? "
                  "AND floor IS ? AND price IS ?", (complex_no, article_no, floor, price)):
        if area_group(r["area_excl"]) == area_group(area):
            return True
    return False


def _floor_match(a, b) -> bool:
    """'3/14' 와 '저/14' 처럼 중개사마다 층을 다르게 적은 경우도 같은 층일 수 있다고 본다"""
    if a == b:
        return True
    (fa, _, ta), (fb, _, tb) = str(a or "").partition("/"), str(b or "").partition("/")
    return bool(ta) and ta == tb and fa.isdigit() != fb.isdigit()


def still_listed(db, r) -> bool:
    """이 매물번호는 사라졌어도 같은 집이 다른 매물번호로 아직 올라와 있는지"""
    for o in db.q("SELECT * FROM listings WHERE complex_no=? AND status='active' AND miss_count=0 AND article_no<>?",
                  (r["complex_no"], r["article_no"])):
        if area_group(o["area_excl"]) != area_group(r["area_excl"]):
            continue
        if o["price"] == r["price"] and _floor_match(o["floor"], r["floor"]):
            return True
        if r["building"] and o["building"] == r["building"] and o["floor"] == r["floor"] \
                and str(r["floor"] or "").partition("/")[0].isdigit() and o["area_excl"] == r["area_excl"]:
            return True
    return False


def recheck_gone(db: DB, hours=24) -> tuple[int, int]:
    """최근 '내려감' 중 아직 올라와 있는 것을 정정. (이미 알린 것 중 정정한 수, 이미 알린 수)"""
    since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
    fixed = sent = 0
    for e in db.q("SELECT * FROM events WHERE type='gone' AND ts>=?", (since,)):
        sent += e["notified"]
        r = db.one("SELECT * FROM listings WHERE article_no=?", (e["ref"],))
        if r and ((r["status"] == "active" and r["miss_count"] == 0) or (r["status"] == "gone" and still_listed(db, r))):
            db.x("UPDATE events SET type='gone_false' WHERE id=?", (e["id"],))
            fixed += e["notified"]
    return fixed, sent


def repair_false_gone(db: DB, cfg, since="2026-12-23T00:00:00") -> int:
    """2026-12-23 네이버가 빈 목록을 준 것을 '내려감'으로 잘못 처리한 것을 한 번만 되돌린다.

    되돌린 매물 중 정말 내려간 것은 조회가 다시 되면 정상 절차(2번 연속 확인)로 다시 판정된다. 되돌린 수를 돌려준다."""
    if db.get_kv("repair_gone_1223"):
        return 0
    n = db.x("UPDATE listings SET status='active', gone_at=NULL, miss_count=0 WHERE status='gone' AND gone_at>=?",
             (since,)).rowcount
    db.x("UPDATE events SET type='gone_false' WHERE type='gone' AND ts>=?", (since,))
    db.x("DELETE FROM snapshots WHERE snap_date>=?", (since[:10],))
    for e in db.q("SELECT id, payload FROM events WHERE type IN ('trade','cancel')"):
        p = json.loads(e["payload"])
        if not _in_scope(p.get("price"), p.get("area"), cfg):
            db.x("DELETE FROM events WHERE id=?", (e["id"],))
    db.set_kv("repair_gone_1223", now())
    return n


def _mass_missing(db, complex_no, missing: int, active: int) -> bool:
    """한 단지 매물이 한꺼번에 많이 안 보이면 조회 이상을 의심해 판정을 미룬다. 4번 연속이면 실제 변화로 인정."""
    k = f"mass_miss_{complex_no}"
    if missing < max(8, active * 0.25):
        db.x("DELETE FROM kv WHERE k=?", (k,))
        return False
    n = int(db.get_kv(k, 0) or 0) + 1
    db.set_kv(k, n)
    return n < 4


def ingest_listings(db: DB, complex_no: str, articles: list[dict], cfg, complete=True, upto=None) -> dict:
    """한 단지의 이번 조회 결과를 반영. complete=False(끝까지 못 받음)면 '내려감' 판정은 하지 않는다.
    upto 가 있으면 그 가격 미만만 조회한 것이므로, 더 비싼 매물은 안 보여도 그대로 둔다."""
    ts = now()
    baseline = db.one("SELECT 1 FROM listings WHERE complex_no=? LIMIT 1", (complex_no,)) is None
    seen = set()
    stats = {"new": 0, "drop": 0, "gone": 0}
    for a in articles:
        no = str(a.get("articleNo"))
        seen.add(no)
        price = parse_price(a.get("dealOrWarrantPrc"))
        area = float(a.get("area2") or 0) or None
        scope = 1 if _in_scope(price, area, cfg) else 0
        desc = a.get("articleFeatureDesc") or ""
        tags = ",".join(a.get("tagList") or [])
        row = db.one("SELECT * FROM listings WHERE article_no=?", (no,))
        if row is None:
            db.x(
                """INSERT INTO listings (article_no,complex_no,area_excl,area_supply,floor,direction,building,price,
                   first_price,description,tags,confirm_ymd,realtor,same_addr_cnt,status,in_scope,first_seen,last_seen)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?,?)""",
                (no, complex_no, area, float(a.get("area1") or 0) or None, a.get("floorInfo"), a.get("direction"),
                 a.get("buildingName"), price, price, desc, tags, a.get("articleConfirmYmd"), a.get("realtorName"),
                 int(a.get("sameAddrCnt") or 1), scope, ts, ts),
            )
            db.x("INSERT INTO price_history VALUES (?,?,?)", (no, price, ts))
            if not baseline and scope and not _dup_active(db, complex_no, no, area, a.get("floorInfo"), price):
                stats["new"] += 1
                db.add_event("new", complex_no, no, {"price": price, "area": area, "floor": a.get("floorInfo")})
            continue
        # 기존 매물
        if row["status"] == "gone" and scope:
            db.add_event("relisted", complex_no, no, {"price": price, "area": area, "floor": a.get("floorInfo")})
        if price is not None and row["price"] is not None and price != row["price"]:
            db.x("INSERT INTO price_history VALUES (?,?,?)", (no, price, ts))
            if price < row["price"] and scope and cfg["urgent"].get("price_drop_alert", True):
                stats["drop"] += 1
                db.add_event("price_drop", complex_no, no,
                             {"old": row["price"], "new": price, "first": row["first_price"], "area": area,
                              "floor": a.get("floorInfo")})
        db.x(
            """UPDATE listings SET price=?, area_excl=?, floor=?, description=?, tags=?, confirm_ymd=?,
               same_addr_cnt=?, status='active', gone_at=NULL, miss_count=0, in_scope=?, last_seen=? WHERE article_no=?""",
            (price, area, a.get("floorInfo"), desc, tags, a.get("articleConfirmYmd"),
             int(a.get("sameAddrCnt") or 1), scope, ts, no),
        )
    # 이번 조회에 없는 매물: 네이버 목록이 조회 중 순서가 바뀌어 잠깐 빠지는 경우가 있어서
    # 2번 연속 안 보일 때만 '내려감(거래완료 추정 또는 철회)'으로 처리
    active = db.q("SELECT * FROM listings WHERE complex_no=? AND status='active'", (complex_no,))
    if upto is not None:
        active = [r for r in active if r["price"] is not None and r["price"] < upto]
    missing = [r for r in active if r["article_no"] not in seen]
    if not complete or _mass_missing(db, complex_no, len(missing), len(active)):
        if missing:
            stats["held"] = len(missing)
        missing = []
    for r in missing:
        miss = (r["miss_count"] or 0) + 1
        if miss < 2:
            db.x("UPDATE listings SET miss_count=? WHERE article_no=?", (miss, r["article_no"]))
            continue
        db.x("UPDATE listings SET status='gone', gone_at=?, miss_count=? WHERE article_no=?", (ts, miss, r["article_no"]))
        if r["in_scope"] and not still_listed(db, r):
            stats["gone"] += 1
            db.add_event("gone", complex_no, r["article_no"],
                         {"price": r["price"], "area": r["area_excl"], "floor": r["floor"],
                          "days": _listed_days(r, ts)})
    evaluate_urgent(db, complex_no, cfg, emit=not baseline)
    return stats


def _recent_urgent(db, complex_no, grp, floor, price, days=7) -> bool:
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    for e in db.q("SELECT payload FROM events WHERE type='urgent' AND complex_no=? AND ts>=?", (complex_no, since)):
        p = json.loads(e["payload"])
        if p.get("price") == price and p.get("floor") == floor and area_group(p.get("area")) == grp:
            return True
    return False


def _listed_days(r, ts):
    """네이버 매물 확인일자(articleConfirmYmd) 기준 등록 기간. 없으면 이 프로그램이 처음 본 날 기준."""
    ymd = r["confirm_ymd"] or ""
    if len(ymd) == 8 and ymd.isdigit():
        start = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}T00:00:00"
    else:
        start = r["first_seen"]
    return _days_between(start, ts)


def _days_between(a, b):
    try:
        return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).days
    except Exception:
        return None


def recent_trade_median(db: DB, complex_no: str, grp: int, cfg):
    months = cfg["urgent"]["recent_trade_months"]
    since = (date.today() - timedelta(days=30 * months)).isoformat()
    rows = db.q(
        "SELECT price, area_excl FROM trades WHERE complex_no=? AND cancelled=0 AND deal_date>=?",
        (complex_no, since),
    )
    prices = [r["price"] for r in rows if area_group(r["area_excl"]) == grp]
    if len(prices) < cfg["urgent"]["min_trades_for_compare"]:
        return None, len(prices)
    return median(prices), len(prices)


def evaluate_urgent(db: DB, complex_no: str, cfg, emit=True):
    u = cfg["urgent"]
    active = db.q("SELECT * FROM listings WHERE complex_no=? AND status='active'", (complex_no,))
    by_grp: dict[int, list] = {}
    for r in active:
        by_grp.setdefault(area_group(r["area_excl"]), []).append(r)
    for grp, rows in by_grp.items():
        med_list = median([r["price"] for r in rows]) if len(rows) >= u["min_listings_for_compare"] else None
        med_trade, n_trade = recent_trade_median(db, complex_no, grp, cfg)
        for r in rows:
            reasons = []
            p = r["price"]
            if p and med_list and p <= med_list * (1 - u["below_listing_median_pct"] / 100):
                reasons.append(f"호가중위 대비 -{(1 - p / med_list) * 100:.1f}%")
            if p and med_trade and p <= med_trade * (1 - u["below_recent_trade_pct"] / 100):
                reasons.append(f"최근실거래 대비 -{(1 - p / med_trade) * 100:.1f}%")
            text = f"{r['description'] or ''} {r['tags'] or ''}"
            kw = [k for k in u["keywords"] if k in text]
            kw_ok = p and (med_list is None or p <= med_list * (1 - u.get("keyword_max_vs_median_pct", 0) / 100))
            if kw and (reasons or kw_ok):
                reasons.append("키워드:" + "/".join(kw))
            reason = " · ".join(reasons) or None
            if reason != r["urgent_reason"]:
                db.x("UPDATE listings SET urgent_reason=? WHERE article_no=?", (reason, r["article_no"]))
                if reason and not r["urgent_reason"] and emit and r["in_scope"] and \
                        not _recent_urgent(db, complex_no, grp, r["floor"], p):
                    db.add_event("urgent", complex_no, r["article_no"], {
                        "price": p, "area": r["area_excl"], "floor": r["floor"], "reason": reason,
                        "listing_median": med_list, "trade_median": med_trade, "trade_n": n_trade,
                    })


# ---------------- 실거래 ----------------
def _digits(name: str) -> str:
    return "".join(ch if ch.isdigit() else " " for ch in name).split()


class ComplexMatcher:
    """국토부 단지명(aptNm)+법정동(+건축년도) -> 네이버 complexNo

    엉뚱한 단지의 거래가 섞이면 최고가가 틀어지므로, 건축년도가 다르거나 차수(숫자)가 다르면 연결하지 않는다."""

    def __init__(self, db: DB, overrides: dict | None = None):
        self.overrides = {normalize_name(k): str(v) for k, v in (overrides or {}).items()}
        self.by_dong: dict[str, list] = {}
        for c in db.q("SELECT complex_no, name, dong, approve_ymd FROM complexes"):
            y = (c["approve_ymd"] or "")[:4]
            self.by_dong.setdefault(c["dong"] or "", []).append(
                (normalize_name(c["name"]), c["complex_no"], int(y) if y.isdigit() else None))

    def match(self, apt_name: str, dong: str, build_year=None) -> str | None:
        n = normalize_name(apt_name)
        if n in self.overrides:
            return self.overrides[n]
        by = int(build_year) if str(build_year or "").isdigit() else None
        cands = self.by_dong.get(dong or "", [])

        def near(y, gap):
            return y is None or by is None or abs(y - by) <= gap

        for name, no, y in cands:
            if name == n and near(y, 2):
                return no
        cands = [c for c in cands if near(c[2], 1)]
        nd = _digits(n)
        for name, no, _ in cands:  # 한쪽이 다른 쪽을 포함 (예: '래미안대치팰리스1단지' vs '래미안대치팰리스')
            d = _digits(name)
            if n and name and (n in name or name in n) and (not nd or not d or nd == d):
                return no
        same = {c[0]: c[1] for c in cands if _digits(c[0]) == nd}
        best = difflib.get_close_matches(n, list(same), n=1, cutoff=0.6)
        return same[best[0]] if best else None


def peak_prices(db: DB) -> dict:
    """(단지, 평형) -> (최고 실거래가, 계약일). 해제된 거래 제외. 과거 실거래를 다 모은 구만 돌려준다."""
    ready = {r["k"][len("peak_ready_"):] for r in db.q("SELECT k FROM kv WHERE substr(k,1,11)='peak_ready_'")}
    out = {}
    for r in db.q("""SELECT t.complex_no, CAST(t.area_excl AS INT) g, MAX(t.price) p, t.deal_date d, c.gu
                     FROM trades t JOIN complexes c USING(complex_no) WHERE t.cancelled=0
                     GROUP BY t.complex_no, g"""):
        if r["gu"] in ready:
            out[(r["complex_no"], r["g"])] = (r["p"], r["d"])
    return out


def vs_peak(peaks: dict, complex_no, area, price):
    """최고 실거래가 대비 등락률. (-15.2, 200000, '2021-10-05') 또는 None"""
    pk = peaks.get((complex_no, area_group(area)))
    if not pk or not pk[0] or not price:
        return None
    return round((price / pk[0] - 1) * 100, 1), pk[0], pk[1]


def ingest_trades(db: DB, rows: list[dict], gu: str, cfg, matcher: ComplexMatcher, baseline=False) -> dict:
    ts = now()
    targets = {r["complex_no"] for r in target_complexes(db, cfg)}
    stats = {"new": 0, "cancel": 0, "unmatched": 0}
    for t in rows:
        cno = matcher.match(t["apt_name"], t["dong"], t.get("build_year"))
        key = f"{t['apt_seq'] or t['apt_name']}|{t['deal_date']}|{t['area_excl']}|{t['floor']}|{t['price']}"
        old = db.one("SELECT * FROM trades WHERE trade_key=?", (key,))
        if old is not None and old["complex_no"] != cno:  # 예전에 엉뚱한 단지로 연결된 거래 바로잡기
            if cno is None:
                db.x("DELETE FROM trades WHERE trade_key=?", (key,))
            else:
                db.x("UPDATE trades SET complex_no=? WHERE trade_key=?", (cno, key))
        if cno is None:
            stats["unmatched"] += 1
            continue
        if cno not in targets or t["area_excl"] > cfg["target"]["max_area_excl"]:
            continue
        if old is None:
            db.x(
                """INSERT INTO trades (trade_key,complex_no,apt_name,apt_seq,gu,dong,area_excl,floor,price,deal_date,
                   cancelled,cancel_date,dealing_type,first_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (key, cno, t["apt_name"], t["apt_seq"], gu, t["dong"], t["area_excl"], t["floor"], t["price"],
                 t["deal_date"], t["cancelled"], t["cancel_date"], t["dealing_type"], ts),
            )
            if not baseline and not t["cancelled"] and _in_scope(t["price"], t["area_excl"], cfg):
                stats["new"] += 1
                prev = _prev_trade(db, cno, t, key)
                db.add_event("trade", cno, key, {
                    "price": t["price"], "area": t["area_excl"], "floor": t["floor"], "deal_date": t["deal_date"],
                    "prev_price": prev["price"] if prev else None, "prev_date": prev["deal_date"] if prev else None,
                    "dealing_type": t["dealing_type"],
                })
        elif t["cancelled"] and not old["cancelled"]:
            db.x("UPDATE trades SET cancelled=1, cancel_date=? WHERE trade_key=?", (t["cancel_date"], key))
            if not baseline and _in_scope(t["price"], t["area_excl"], cfg):
                stats["cancel"] += 1
                db.add_event("cancel", cno, key, {"price": t["price"], "area": t["area_excl"],
                                                  "floor": t["floor"], "deal_date": t["deal_date"]})
    for c in targets:
        evaluate_urgent(db, c, cfg, emit=not baseline)
    return stats


def _prev_trade(db: DB, cno, t, key):
    for r in db.q("SELECT * FROM trades WHERE complex_no=? AND cancelled=0 AND trade_key<>? AND deal_date<=? "
                  "ORDER BY deal_date DESC", (cno, key, t["deal_date"])):
        if area_group(r["area_excl"]) == area_group(t["area_excl"]):
            return r
    return None


# ---------------- 매물동향 스냅샷 ----------------
def take_snapshot(db: DB, cfg):
    today = date.today().isoformat()
    for c in target_complexes(db, cfg):
        rows = db.q("SELECT price, area_excl FROM listings WHERE complex_no=? AND status='active'",
                    (c["complex_no"],))
        groups: dict[int, list] = {}
        for r in rows:
            if r["area_excl"] and r["area_excl"] <= cfg["target"]["max_area_excl"]:
                groups.setdefault(area_group(r["area_excl"]), []).append(r["price"])
        for g, prices in groups.items():
            db.x("INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?,?,?)",
                 (today, c["complex_no"], g, len(prices), min(prices), int(median(prices))))
