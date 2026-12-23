"""인터넷 없이 가짜 데이터로 동작을 미리 보는 데모. 실제 시세가 아닙니다."""
import os
from datetime import date, timedelta

from . import core, dashboard, notify
from .db import DB

COMPLEXES = [
    {"complexNo": "900001", "complexName": "예시단지A", "totalHouseholdCount": 1200, "cortarNo": "1171010100"},
    {"complexNo": "900002", "complexName": "예시단지B", "totalHouseholdCount": 800, "cortarNo": "1165010100"},
    {"complexNo": "900003", "complexName": "소규모단지C", "totalHouseholdCount": 300, "cortarNo": "1168010100"},
]


def art(no, price, area=59.9, floor="10/25", desc=""):
    return {"articleNo": no, "dealOrWarrantPrc": price, "area1": 80, "area2": area, "floorInfo": floor,
            "direction": "남향", "articleFeatureDesc": desc, "tagList": [], "articleConfirmYmd": "20261221"}


def run_demo(cfg):
    os.environ.pop("TELEGRAM_BOT_TOKEN", None)  # 데모는 콘솔로만
    path = os.path.join(os.path.dirname(cfg["dashboard_path"]), "demo.db")
    if os.path.exists(path):
        os.remove(path)
    db = DB(path)
    core.upsert_complex(db, COMPLEXES[0], "송파구", "가락동")
    core.upsert_complex(db, COMPLEXES[1], "서초구", "반포동")
    core.upsert_complex(db, COMPLEXES[2], "강남구", "역삼동")

    # 1회차: 기준선 (알림 없음)
    core.ingest_listings(db, "900001", [art("a1", "17억 5,000"), art("a2", "17억 8,000"), art("a3", "18억"),
                                        art("a4", "18억 2,000"), art("a5", "19억 5,000", 84.9)], cfg)
    core.ingest_listings(db, "900002", [art("b1", "19억 9,000", 59.8), art("b2", "21억", 59.8)], cfg)
    # 실거래 기준선
    m = core.ComplexMatcher(db)
    d = lambda k: (date.today() - timedelta(days=k)).isoformat()
    base = [{"apt_name": "예시단지A", "apt_seq": "S1", "dong": "가락동", "area_excl": 59.9, "floor": "8",
             "price": p, "deal_date": d(k), "cancelled": 0, "cancel_date": None, "dealing_type": "중개거래"}
            for p, k in ((178000, 40), (176000, 70), (180000, 100), (208000, 1800))]
    db.set_kv("peak_ready_송파구", "1")
    core.ingest_trades(db, base, "송파구", cfg, m, baseline=True)

    # 2회차: 변화 발생
    core.ingest_listings(db, "900001", [
        art("a1", "17억 5,000"),
        art("a2", "16억 9,000"),                       # 가격 인하 + 실거래 대비 싸짐
        art("a4", "18억 2,000"),                       # a3 내려감
        art("a5", "19억 5,000", 84.9),
        art("a6", "16억 3,000", desc="급매 집주인 근저당 정리 조건, 빠른 매도"),  # 신규 급매
    ], cfg)
    new_trade = [dict(base[0], price=171000, deal_date=d(3), floor="12")]
    core.ingest_trades(db, base + new_trade, "송파구", cfg, m)
    core.take_snapshot(db, cfg)

    print("\n========== 즉시 알림 (휴대폰 텔레그램으로 이렇게 옵니다) ==========")
    notify.flush_instant(db, cfg)
    print("\n========== 매일 아침 요약 ==========")
    notify.send_telegram(notify.daily_report(db, cfg))
    out = dashboard.build(db, cfg, os.path.join(os.path.dirname(cfg["dashboard_path"]), "demo_dashboard.html"))
    print(f"\n대시보드 미리보기: {out}")
