import run
from monitor import core, molit, notify
from monitor.db import DB


def _db():
    db = DB(":memory:")
    up = lambda no, name, ymd: core.upsert_complex(
        db, {"complexNo": no, "complexName": name, "totalHouseholdCount": 900, "useApproveYmd": ymd}, "송파구", "가락동")
    up("1", "예시2차", "19990101")
    up("2", "예시4차", "19990601")
    up("3", "새예시", "20180101")
    return db


def _t(name, price, d, area=59.9, year="1999", cancelled=0):
    return {"apt_name": name, "apt_seq": name, "dong": "가락동", "area_excl": area, "floor": "3", "price": price,
            "deal_date": d, "cancelled": cancelled, "cancel_date": None, "dealing_type": None, "build_year": year}


def test_matcher_rejects_other_phase_and_year():
    m = core.ComplexMatcher(_db())
    assert m.match("예시2차아파트", "가락동", "1999") == "1"
    assert m.match("예시3차", "가락동", "1999") is None
    assert m.match("새예시1단지", "가락동", "2018") == "3"
    assert m.match("새예시", "가락동", "1985") is None


def test_peak_ignores_cancelled_and_other_area_and_waits_until_ready():
    db, cfg = _db(), run.load_cfg()
    rows = [_t("예시2차", 200000, "2021-10-05"), _t("예시2차", 250000, "2022-01-01", cancelled=1),
            _t("예시2차", 300000, "2021-10-05", area=84.9), _t("예시2차", 150000, "2026-10-01")]
    core.ingest_trades(db, rows, "송파구", cfg, core.ComplexMatcher(db), baseline=True)
    assert core.peak_prices(db) == {}
    db.set_kv("peak_ready_송파구", "1")
    v = core.vs_peak(core.peak_prices(db), "1", 59.7, 170000)
    assert v == (-15.0, 200000, "2021-10-05")
    assert notify.peak_text(v) == "🔻 <b>최고가比 -15.0%</b> <i>(20억, 21.10)</i>"


def test_wrongly_linked_trade_is_corrected():
    db, cfg = _db(), run.load_cfg()
    t = _t("예시2차", 200000, "2021-10-05")
    core.ingest_trades(db, [t], "송파구", cfg, core.ComplexMatcher(db), baseline=True)
    db.x("UPDATE trades SET complex_no='2'")
    core.ingest_trades(db, [t], "송파구", cfg, core.ComplexMatcher(db), baseline=True)
    assert db.one("SELECT complex_no c FROM trades")["c"] == "1"


def test_backfill_resumes_and_is_silent(monkeypatch):
    db, cfg = _db(), run.load_cfg()
    cfg["extra_complexes"] = []
    db.set_kv("molit_key", "k")
    seen, sent = [], []

    def fetch(key, lawd, ym):
        seen.append((lawd, ym))
        if len(seen) == 100:
            raise RuntimeError("temporary")
        return []
    monkeypatch.setattr(molit, "fetch_month", fetch)
    monkeypatch.setattr(notify, "send_telegram", lambda t: sent.append(t) or True)
    assert run.backfill_peaks(db, cfg) is False and not seen   # 키 동작 확인 전에는 안 함
    db.set_kv("last_trades_ok", "2026-12-23T00:00:00")
    for _ in range(30):
        try:
            if not run.backfill_peaks(db, cfg):
                break
        except RuntimeError:
            pass
    n = len(run._recent_months(400)) and len({ym for _, ym in seen})
    assert len(set(seen)) == n * 3
    assert "201901" in {ym for _, ym in seen}
    assert not ({ym for _, ym in seen} & set(run._recent_months(3)))
    assert len(sent) == 1 and not db.q("SELECT * FROM events")
