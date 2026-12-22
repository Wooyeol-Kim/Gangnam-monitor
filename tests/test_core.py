import copy

import yaml

from monitor import core, molit
from monitor.db import DB
from monitor.util import fmt_price, parse_price

CFG = yaml.safe_load(open(__file__.rsplit("/", 2)[0] + "/config.yaml", encoding="utf-8"))


def test_price():
    assert parse_price("19억 5,000") == 195000
    assert parse_price("9억") == 90000
    assert parse_price("8,500") == 8500
    assert parse_price("") is None
    assert fmt_price(195000) == "19억 5,000" and fmt_price(200000) == "20억"


XML = """<response><header><resultCode>000</resultCode><resultMsg>OK</resultMsg></header><body><items>
<item><aptNm>예시단지A</aptNm><aptSeq>11710-1</aptSeq><umdNm>가락동</umdNm><excluUseAr>59.99</excluUseAr>
<floor>12</floor><dealAmount>171,000</dealAmount><dealYear>2026</dealYear><dealMonth>12</dealMonth><dealDay>3</dealDay>
<cdealType>O</cdealType><cdealDay>26.12.15</cdealDay><dealingGbn>중개거래</dealingGbn></item>
</items></body></response>"""


def test_molit_parse():
    r = molit.parse_items(XML)[0]
    assert r["price"] == 171000 and r["deal_date"] == "2026-12-03" and r["cancelled"] == 1
    assert r["area_excl"] == 59.99


def _db():
    db = DB(":memory:")
    core.upsert_complex(db, {"complexNo": "1", "complexName": "예시단지A", "totalHouseholdCount": 900}, "송파구", "가락동")
    return db


def test_matcher():
    db = _db()
    m = core.ComplexMatcher(db)
    assert m.match("예시단지A아파트", "가락동") == "1"
    assert m.match("예시단지A", "문정동") is None


def test_cancel_event():
    db = _db()
    m = core.ComplexMatcher(db)
    row = molit.parse_items(XML)[0]
    ok = dict(row, cancelled=0, cancel_date=None)
    core.ingest_trades(db, [ok], "송파구", CFG, m, baseline=False)
    core.ingest_trades(db, [row], "송파구", CFG, m, baseline=False)
    types = [r["type"] for r in db.q("SELECT type FROM events ORDER BY id")]
    assert types == ["trade", "cancel"]


def test_out_of_scope_no_alert():
    db = _db()
    a = lambda no, p, ar=59.9: {"articleNo": no, "dealOrWarrantPrc": p, "area2": ar}
    core.ingest_listings(db, "1", [a("x", "21억"), a("y", "15억", 114.9)], CFG)
    core.ingest_listings(db, "1", [a("x", "20억 5,000"), a("z", "16억")], CFG)  # y 사라짐(범위밖), x 인하(범위밖)
    assert [r["type"] for r in db.q("SELECT type FROM events")] == ["new"]


def test_duplicate_listing_not_gone_and_small_excluded():
    db = _db()
    a = lambda no, p, ar=59.9, fl="5/20": {"articleNo": no, "dealOrWarrantPrc": p, "area2": ar, "floorInfo": fl}
    core.ingest_listings(db, "1", [a("x", "15억"), a("y", "15억")], CFG)          # 같은 집 두 중개사
    core.ingest_listings(db, "1", [a("x", "15억"), a("s", "9억", 35.0)], CFG)    # y만 내려감, 소형 신규
    core.ingest_listings(db, "1", [a("x", "15억"), a("s", "9억", 35.0)], CFG)
    assert [r["type"] for r in db.q("SELECT type FROM events")] == []


def test_gone_after_two_misses():
    db = _db()
    a = lambda no, p: {"articleNo": no, "dealOrWarrantPrc": p, "area2": 59.9, "floorInfo": "3/20",
                       "articleConfirmYmd": "20261201"}
    core.ingest_listings(db, "1", [a("x", "15억"), a("y", "16억")], CFG)
    core.ingest_listings(db, "1", [a("x", "15억")], CFG)
    assert db.q("SELECT type FROM events") == []
    core.ingest_listings(db, "1", [a("x", "15억")], CFG)
    ev = db.q("SELECT type, payload FROM events")
    assert [e["type"] for e in ev] == ["gone"] and '"days": ' in ev[0]["payload"]


def test_exclusions():
    db = DB(":memory:")
    up = lambda no, name, dong, ymd: core.upsert_complex(
        db, {"complexNo": no, "complexName": name, "totalHouseholdCount": 900, "useApproveYmd": ymd}, "송파구", dong)
    up("1", "송파파인타운1단지", "장지동", "20071201")
    up("2", "송파와이즈더샵", "장지동", "20171101")
    up("3", "위례포레샤인15단지", "거여동", "20160801")
    up("4", "힐스테이트송파위례", "학암동", "20170101")
    up("5", "헬리오시티", "가락동", "20181231")
    assert [c["complex_no"] for c in core.target_complexes(db, CFG)] == ["1", "5"]
