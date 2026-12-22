import json
import os
import sqlite3
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS complexes (
  complex_no TEXT PRIMARY KEY, name TEXT, gu TEXT, dong TEXT, cortar_no TEXT,
  households INTEGER, approve_ymd TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS listings (
  article_no TEXT PRIMARY KEY, complex_no TEXT, area_excl REAL, area_supply REAL,
  floor TEXT, direction TEXT, building TEXT, price INTEGER, first_price INTEGER,
  description TEXT, tags TEXT, confirm_ymd TEXT, realtor TEXT, same_addr_cnt INTEGER,
  status TEXT DEFAULT 'active', in_scope INTEGER DEFAULT 1, miss_count INTEGER DEFAULT 0,
  first_seen TEXT, last_seen TEXT, gone_at TEXT, urgent_reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_listings_complex ON listings(complex_no, status);
CREATE TABLE IF NOT EXISTS price_history (
  article_no TEXT, price INTEGER, seen_at TEXT
);
CREATE TABLE IF NOT EXISTS trades (
  trade_key TEXT PRIMARY KEY, complex_no TEXT, apt_name TEXT, apt_seq TEXT, gu TEXT,
  dong TEXT, area_excl REAL, floor TEXT, price INTEGER, deal_date TEXT,
  cancelled INTEGER DEFAULT 0, cancel_date TEXT, dealing_type TEXT, first_seen TEXT
);
CREATE INDEX IF NOT EXISTS ix_trades_complex ON trades(complex_no, deal_date);
CREATE TABLE IF NOT EXISTS snapshots (
  snap_date TEXT, complex_no TEXT, area_grp INTEGER, cnt INTEGER,
  min_price INTEGER, median_price INTEGER,
  PRIMARY KEY (snap_date, complex_no, area_grp)
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, type TEXT, complex_no TEXT,
  ref TEXT, payload TEXT, notified INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(listings)")}
        if "miss_count" not in cols:  # 이전 버전 DB 업그레이드
            self.conn.execute("ALTER TABLE listings ADD COLUMN miss_count INTEGER DEFAULT 0")
            self.conn.commit()

    def q(self, sql, args=()):
        return self.conn.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        return self.conn.execute(sql, args).fetchone()

    def x(self, sql, args=()):
        cur = self.conn.execute(sql, args)
        self.conn.commit()
        return cur

    def add_event(self, type_: str, complex_no: str | None, ref: str | None, payload: dict):
        self.x(
            "INSERT INTO events (ts,type,complex_no,ref,payload) VALUES (?,?,?,?,?)",
            (now(), type_, complex_no, ref, json.dumps(payload, ensure_ascii=False)),
        )

    def get_kv(self, k, default=None):
        r = self.one("SELECT v FROM kv WHERE k=?", (k,))
        return r["v"] if r else default

    def set_kv(self, k, v):
        self.x("INSERT OR REPLACE INTO kv (k,v) VALUES (?,?)", (k, str(v)))
