from datetime import datetime as real_dt

import run
from monitor import core
from monitor.db import DB


def _cycle(monkeypatch, tmp_path, hh, mm, sent=True):
    calls = []

    class FakeDT(real_dt):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 23, hh, mm)

    monkeypatch.setattr(run, "datetime", FakeDT)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("SITE_DIR", str(tmp_path))
    monkeypatch.setattr(run, "cmd_poll", lambda db, cfg: calls.append("poll"))
    monkeypatch.setattr(run, "cmd_trades", lambda db, cfg: calls.append("trades"))
    monkeypatch.setattr(run.notify, "send_telegram", lambda t: calls.append("report") or sent)
    cfg = run.load_cfg()
    cfg["extra_complexes"] = []
    db = DB(":memory:")
    core.upsert_complex(db, {"complexNo": "1", "complexName": "A", "totalHouseholdCount": 900}, "송파구", "가락동")
    db.set_kv("last_setup", "2026-12-22T09:00:00")
    run.cmd_cycle(db, cfg)
    return calls, db


def test_report_before_poll(monkeypatch, tmp_path):
    calls, db = _cycle(monkeypatch, tmp_path, 8, 3)
    assert calls == ["report", "poll", "trades"]
    assert db.get_kv("last_report_date")


def test_no_poll_just_before_report(monkeypatch, tmp_path):
    assert "poll" not in _cycle(monkeypatch, tmp_path, 7, 40)[0]
    assert "poll" in _cycle(monkeypatch, tmp_path, 7, 10)[0]


def test_failed_report_is_retried(monkeypatch, tmp_path):
    assert _cycle(monkeypatch, tmp_path, 8, 3, sent=False)[1].get_kv("last_report_date") is None
