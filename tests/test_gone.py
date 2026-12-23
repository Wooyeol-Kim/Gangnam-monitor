import run
from monitor import core, notify
from monitor.db import DB
from monitor.naver import NaverLand

CFG = run.load_cfg()


def _db():
    db = DB(":memory:")
    core.upsert_complex(db, {"complexNo": "1", "complexName": "A", "totalHouseholdCount": 900}, "송파구", "가락동")
    return db


def a(no, p="15억", fl="3/20", b="101동"):
    return {"articleNo": no, "dealOrWarrantPrc": p, "area2": 59.9, "floorInfo": fl, "buildingName": b}


def _types(db):
    return [r["type"] for r in db.q("SELECT type FROM events WHERE type<>'new'")]


def _client(monkeypatch, pages):
    nv = NaverLand.__new__(NaverLand)
    nv.last_status = 200
    it = iter(pages)
    monkeypatch.setattr(nv, "get", lambda *x, **k: next(it), raising=False)
    return nv


def test_partial_responses_are_flagged(monkeypatch):
    ok = {"articleList": [a("x")], "isMoreData": True}
    assert _client(monkeypatch, [ok, {"articleList": [], "isMoreData": False}]).articles("1")[1] is True
    assert _client(monkeypatch, [ok, None]).articles("1") == ([a("x")], False, None)
    assert _client(monkeypatch, [None]).articles("1") == ([], False, None)
    assert _client(monkeypatch, [{"error": 1}]).articles("1") == ([], False, None)
    assert _client(monkeypatch, [ok, ok]).articles("1", max_pages=2)[1] is False


def test_incomplete_never_marks_gone():
    db = _db()
    core.ingest_listings(db, "1", [a("x"), a("y", "16억")], CFG)
    for _ in range(4):
        core.ingest_listings(db, "1", [], CFG, complete=False)
    assert _types(db) == []


def test_mass_disappearance_held_then_accepted():
    db = _db()
    full = [a(str(i), f"{10 + i % 9}억", f"{i + 1}/40", f"{i}동") for i in range(20)]
    core.ingest_listings(db, "1", full, CFG)
    for _ in range(3):
        core.ingest_listings(db, "1", full[:5], CFG)
    assert _types(db) == []
    for _ in range(2):
        core.ingest_listings(db, "1", full[:5], CFG)
    assert _types(db) == ["gone"] * 15


def test_same_home_under_new_number_is_not_gone():
    db = _db()
    core.ingest_listings(db, "1", [a("x"), a("y", "16억", "7/20")], CFG)
    new = [a("x2", fl="저/20"), a("y2", "15억 5,000", "7/20")]  # 층 표기만 / 가격만 바뀐 새 번호
    for _ in range(3):
        core.ingest_listings(db, "1", new, CFG)
    assert "gone" not in _types(db)


def test_recheck_corrects_returned_listing():
    db = _db()
    core.ingest_listings(db, "1", [a("x"), a("y", "16억", "7/20")], CFG)
    for _ in range(2):
        core.ingest_listings(db, "1", [a("x")], CFG)
    assert _types(db) == ["gone"]
    db.x("UPDATE events SET notified=1")
    assert core.recheck_gone(db) == (0, 1)
    core.ingest_listings(db, "1", [a("x"), a("y", "16억", "7/20")], CFG)
    assert core.recheck_gone(db) == (1, 1)
    assert "gone" not in _types(db)


def test_many_gone_collapsed():
    db = _db()
    for i in range(5):
        db.add_event("gone", "1", str(i), {"price": 150000 + i * 1000, "area": 59.9, "floor": f"{i}/20", "days": 1})
    txt = notify.build_digest(db, db.q("SELECT * FROM events"))
    assert "내려감 5건: 59㎡ 5건(15억~15.4억)" in txt and txt.count("✅") == 1


def test_stops_after_price_cap_only_when_sorted(monkeypatch):
    pg = lambda *p: {"articleList": [a(str(i) + x, x) for i, x in enumerate(p)], "isMoreData": True}
    arts, complete, upto = _client(monkeypatch, [pg("15억", "19억"), pg("21억", "22억")]).articles("1", stop_price=200000)
    assert (len(arts), complete, upto) == (4, True, 220000)
    out = _client(monkeypatch, [pg("19억", "15억"), pg("21억", "22억")]).articles("1", max_pages=2, stop_price=200000)
    assert out[1] is False


def test_expensive_listings_kept_on_light_scan():
    db = _db()
    core.ingest_listings(db, "1", [a("x"), a("y", "16억", "7/20"), a("z", "25억", "9/20")], CFG)
    for _ in range(3):
        core.ingest_listings(db, "1", [a("x")], CFG, upto=220000)
    st = {r["article_no"]: r["status"] for r in db.q("SELECT * FROM listings")}
    assert st == {"x": "active", "y": "gone", "z": "active"}


class FakeNaver:
    problem = "HTTP 429"

    def __init__(self, ok):
        self.ok, self.calls = ok, []

    def articles(self, no, *x, **k):
        self.calls.append(no)
        return ([a("n" + no)], True, None) if len(self.calls) <= self.ok else ([], False, None)


def test_stops_hammering_backs_off_and_recovers(monkeypatch, tmp_path):
    db, sent = DB(":memory:"), []
    for i in range(10):
        core.upsert_complex(db, {"complexNo": str(i), "complexName": "A", "totalHouseholdCount": 900}, "송파구", "가락동")
    monkeypatch.setattr(notify, "send_telegram", lambda t: sent.append(t) or True)
    monkeypatch.setattr(run.dashboard, "build", lambda *x: "")
    nv = FakeNaver(4)
    monkeypatch.setattr(run, "naver_client", lambda cfg: nv)
    run.cmd_poll(db, CFG)
    assert len(nv.calls) == 7 and db.get_kv("naver_fail_streak") == "1" and "429" in sent[0]
    done = set(nv.calls[:4])
    nv2 = FakeNaver(99)
    monkeypatch.setattr(run, "naver_client", lambda cfg: nv2)
    run.cmd_poll(db, CFG)
    assert not set(nv2.calls[:6]) & done
    assert db.get_kv("naver_fail_streak") == "0" and "다시 돼요" in sent[-1]
    assert [run.poll_interval(CFG, n) for n in range(5)] == [120, 240, 480, 720, 720]


def test_repair_restores_once_and_drops_out_of_scope_trades():
    db = _db()
    core.ingest_listings(db, "1", [a("x"), a("y", "16억", "7/20")], CFG)
    db.x("UPDATE listings SET status='gone', gone_at='2026-12-23T18:35:00'")
    db.x("INSERT INTO events (ts,type,complex_no,ref,payload) VALUES ('2026-12-23T18:35:00','gone','1','x','{}')")
    db.add_event("trade", "1", "t1", {"price": 465000, "area": 80.0})
    db.add_event("trade", "1", "t2", {"price": 117000, "area": 28.0})
    db.add_event("trade", "1", "t3", {"price": 190000, "area": 59.0})
    assert core.repair_false_gone(db, CFG) == 2
    assert _types(db) == ["gone_false", "trade"]
    assert db.one("SELECT COUNT(*) n FROM listings WHERE status='active'")["n"] == 2
    db.x("UPDATE listings SET status='gone', gone_at='2026-12-25T18:35:00'")
    assert core.repair_false_gone(db, CFG) == 0


def test_report_warns_when_listings_are_stale():
    db = _db()
    db.set_kv("last_poll_ok", "2026-12-20T17:35:00")
    assert "12/20 17:35 이전 기준" in notify.daily_report(db, CFG)


def test_trade_alerts_follow_area_and_price_limits():
    db = _db()
    t = lambda p, ar: {"apt_name": "A", "apt_seq": "A", "dong": "가락동", "area_excl": ar, "floor": "3", "price": p,
                       "deal_date": "2026-12-20", "cancelled": 0, "cancel_date": None, "dealing_type": None}
    core.ingest_trades(db, [t(190000, 59.9), t(315000, 84.9), t(117000, 28.0)], "송파구", CFG, core.ComplexMatcher(db))
    assert _types(db) == ["trade"]
    assert db.one("SELECT COUNT(*) n FROM trades")["n"] == 3   # 최고가 계산용으로는 모두 저장
