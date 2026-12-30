import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run


def _main(monkeypatch, paused):
    calls = []
    monkeypatch.setattr(run, "load_env", lambda: None)
    monkeypatch.setattr(run, "load_cfg", lambda: {"paused": paused, "db_path": ":memory:"})
    monkeypatch.setattr(run, "DB", lambda p: calls.append("db"))
    monkeypatch.setattr(run, "ensure_chat_id", lambda db: calls.append("chat"))
    monkeypatch.setattr(run, "cmd_cycle", lambda db, cfg: calls.append("cycle"))
    monkeypatch.setattr(sys, "argv", ["run.py", "cycle"])
    run.main()
    return calls


def test_paused_cycle_does_nothing(monkeypatch):
    assert _main(monkeypatch, True) == []


def test_unpaused_cycle_runs(monkeypatch):
    assert _main(monkeypatch, False) == ["db", "chat", "cycle"]
