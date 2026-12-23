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
    it = iter(pages)
    monkeypatch.setattr(nv, "get", lambda *x, **k: next(it), raising=False)
    return nv


def test_partial_responses_are_flagged(monkeypatch):
    ok = {"articleList": [a("x")], "isMoreData": True}
    assert _client(monkeypatch, [ok, {"articleList": [], "isMoreData": False}]).articles("1")[1] is True
    assert _client(monkeypatch, [ok, None]).articles("1") == ([a("x")], False)
    assert _client(monkeypatch, [None]).articles("1") == ([], False)
    assert _client(monkeypatch, [{"error": 1}]).articles("1") == ([], False)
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
