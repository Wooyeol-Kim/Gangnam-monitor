"""강남3구 급매물 모니터 실행기

  python run.py setup      # 강남3구 단지 목록 수집 (처음 1번, 이후 한 달에 한 번 정도)
  python run.py poll       # 매물 1회 조회 -> 변동 알림
  python run.py trades     # 국토부 실거래 1회 조회 -> 계약/해제 알림
  python run.py report     # 매물동향 요약 + 대시보드 파일을 텔레그램으로
  python run.py cycle      # 클라우드 예약실행용: 지금 할 차례인 작업만 1회 실행
  python run.py watch      # 위 작업을 설정 주기대로 계속 반복 (켜두기용)
  python run.py serve      # 대시보드를 집 와이파이에서 휴대폰으로 열기 (http://PC주소:8000)
  python run.py demo       # 인터넷 없이 가짜 데이터로 알림/대시보드 미리보기
"""
import argparse
import logging
import os
import random
import sys
import time
from datetime import date, datetime, timedelta

import yaml

from monitor import core, dashboard, notify
from monitor.db import DB
from monitor.util import diag

log = logging.getLogger("monitor")
HERE = os.path.dirname(os.path.abspath(__file__))


def load_env():
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for ln in open(p, encoding="utf-8"):
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln:
                k, v = ln.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def load_cfg():
    with open(os.path.join(HERE, "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    for k in ("db_path", "dashboard_path"):
        if not os.path.isabs(cfg[k]):
            cfg[k] = os.path.join(HERE, cfg[k])
    return cfg


def ensure_chat_id(db):
    """TELEGRAM_CHAT_ID 를 안 넣었으면 봇에게 온 메시지에서 자동으로 찾아 저장."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    diag(f"텔레그램 토큰 {'있음' if token else '없음(TELEGRAM_BOT_TOKEN 시크릿 확인)'}, "
         f"chat id 시크릿 {'있음' if os.environ.get('TELEGRAM_CHAT_ID') else '없음'}")
    if os.environ.get("TELEGRAM_CHAT_ID"):
        return
    cid = db.get_kv("telegram_chat_id")
    if not cid and token:
        import requests
        try:
            res = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20).json()
            diag(f"getUpdates ok={res.get('ok')} 메시지 {len(res.get('result', []))}개 {res.get('description', '')}")
            for u in reversed(res.get("result", [])):
                chat = (u.get("message") or u.get("my_chat_member") or {}).get("chat")
                if chat:
                    cid = str(chat["id"])
                    break
        except Exception as e:
            log.warning("텔레그램 chat id 자동 확인 실패: %s", e)
        if cid:
            db.set_kv("telegram_chat_id", cid)
            os.environ["TELEGRAM_CHAT_ID"] = cid
            from monitor import notify as _n
            _n.send_telegram("✅ 급매 모니터와 연결됐어요. 이제 이 채팅으로 알림이 옵니다.")
        else:
            diag("chat id 못 찾음: 봇에게 메시지를 보냈는지 확인", "warning")
            log.warning("chat id 를 못 찾음: 텔레그램에서 봇에게 아무 메시지나 보낸 뒤 다시 실행하세요.")
    if cid:
        os.environ["TELEGRAM_CHAT_ID"] = cid


def naver_client(cfg):
    from monitor.naver import NaverLand
    n = cfg["naver"]
    return NaverLand(n["min_delay"], n["max_delay"])


def all_gus(cfg) -> dict:
    """강남3구 + 추가 단지가 있는 구 (구 이름 -> 코드)"""
    out = dict(cfg["target"]["gu"])
    for e in cfg.get("extra_complexes") or []:
        out.setdefault(e["gu"], {"cortar": e["cortar"], "lawd": e["lawd"]})
    return out


def missing_extras(db, cfg) -> list:
    from monitor.util import normalize_name
    have = [normalize_name(r["name"]) for r in db.q("SELECT name FROM complexes")]
    return [n for e in cfg.get("extra_complexes") or [] for n in e["names"]
            if not any(normalize_name(n) in h for h in have)]


def setup_extras(db, cfg, nv=None):
    from monitor.util import normalize_name
    nv = nv or naver_client(cfg)
    for e in cfg.get("extra_complexes") or []:
        wanted = [normalize_name(n) for n in e["names"]]
        for d in nv.dongs(e["cortar"]):
            for c in nv.complexes_in_dong(d["cortarNo"]):
                if any(w in normalize_name(c.get("complexName")) for w in wanted):
                    core.upsert_complex(db, c, e["gu"], d["cortarName"])
                    log.info("추가 단지: %s (%s세대)", c.get("complexName"), c.get("totalHouseholdCount"))


def cmd_setup(db, cfg):
    nv = naver_client(cfg)
    setup_extras(db, cfg, nv)
    for gu, codes in cfg["target"]["gu"].items():
        dongs = nv.dongs(codes["cortar"])
        log.info("%s: 법정동 %d개", gu, len(dongs))
        for d in dongs:
            for c in nv.complexes_in_dong(d["cortarNo"]):
                core.upsert_complex(db, c, gu, d["cortarName"])
    tg = core.target_complexes(db, cfg)
    diag(f"단지 목록 수집 완료: 전체 {db.one('SELECT COUNT(*) n FROM complexes')['n']}개, 대상 {len(tg)}개")
    print(f"대상 단지 {len(tg)}개 (세대수 {cfg['target']['min_households']} 이상)")
    for c in tg:
        print(f"  {c['gu']} {c['dong']:<6} {c['name']} ({c['households']}세대) #{c['complex_no']}")


def poll_interval(cfg, streak: int) -> int:
    """매물 조회 간격(분). 막히면 2배씩 늘려 최대 12시간"""
    base = cfg["schedule"]["listing_interval_min"]
    return min(base * 2 ** min(streak, 10), max(base, 720))


def cmd_poll(db, cfg):
    from monitor.naver import NaverBlocked
    tg = core.target_complexes(db, cfg)
    if not tg:
        sys.exit("단지 목록이 없습니다. 먼저 `python run.py setup` 을 실행하세요.")
    tot = {"new": 0, "drop": 0, "gone": 0, "fail": 0, "ok": 0, "held": 0, "partial": 0}
    nv = naver_client(cfg)
    day_ago = (datetime.now() - timedelta(hours=20)).isoformat(timespec="seconds")
    full_left = -(-len(tg) // 6)  # 전체 가격대 조회는 하루에 걸쳐 나눠서
    in_row = 0
    # 오래 못 본 단지부터 (중간에 막혀도 매번 같은 단지만 보지 않도록)
    for c in sorted(tg, key=lambda c: db.get_kv(f"polled_{c['complex_no']}", "")):
        no = c["complex_no"]
        first = db.one("SELECT 1 FROM listings WHERE complex_no=? LIMIT 1", (no,)) is None
        full = first or (full_left > 0 and db.get_kv(f"full_{no}", "") < day_ago)
        try:
            arts, complete, upto = nv.articles(no, cfg["naver"]["max_pages_per_complex"],
                                               stop_price=None if full else cfg["target"]["max_price"])
        except NaverBlocked as e:
            log.warning("%s 조회 실패: %s", c["name"], e)
            arts, complete, upto = [], False, None
        if not arts and not complete:
            tot["fail"] += 1
            in_row += 1
            if in_row >= 3:  # 계속 막히는데 더 두드리면 차단만 길어지므로 이번 회차는 그만
                break
            continue
        in_row = 0
        tot["ok"] += 1
        tot["partial"] += not complete
        s = core.ingest_listings(db, no, arts, cfg, complete=complete, upto=upto)
        for k in s:
            tot[k] += s[k]
        stamp = datetime.now().isoformat(timespec="seconds")
        db.set_kv(f"polled_{no}", stamp)
        if full:
            full_left -= 1
            if complete:
                db.set_kv(f"full_{no}", stamp)
    streak = int(db.get_kv("naver_fail_streak", 0) or 0)
    if tot["ok"] == 0 or in_row >= 3:
        streak += 1
        db.set_kv("naver_fail_streak", streak)
        db.set_kv("naver_problem", nv.problem or "알 수 없음")
        if streak == 1:
            notify.send_telegram(f"⏸️ 네이버가 매물 조회를 받아주지 않아 잠시 쉬어요. 이유: {nv.problem or '알 수 없음'}\n"
                                 f"약 {poll_interval(cfg, streak) // 60}시간 뒤 다시 해보고, 계속 막히면 간격을 더 늘려요. "
                                 "풀리면 알려드릴게요. 따로 하실 일은 없어요.")
    else:
        if streak:
            notify.send_telegram("▶️ 네이버 매물 조회가 다시 돼요.")
        db.set_kv("naver_fail_streak", 0)
    if tot["ok"]:
        db.set_kv("last_poll_ok", datetime.now().isoformat(timespec="seconds"))
    fixed, sent = core.recheck_gone(db)
    if fixed >= 3:
        notify.send_telegram(f"🔁 <b>정정</b> 최근 24시간 '내려감'으로 알린 {sent}건 중 {fixed}건은 아직 네이버에 올라와 있어요.")
    db.set_kv("last_poll_stats", f"단지 {tot['ok']}/{len(tg)} · 일부만 받음 {tot['partial']} · 내려감 {tot['gone']} · 판정 보류 {tot['held']}")
    if tot["ok"]:  # 조회를 못 한 날의 숫자를 매물동향에 남기지 않음
        core.take_snapshot(db, cfg)
    n = notify.flush_instant(db, cfg)
    dashboard.build(db, cfg)
    log.info("매물 조회 끝: %s, 알림 %d건", tot, n)
    diag(f"매물 조회: 단지 성공 {tot['ok']} / 실패 {tot['fail']}, 신규 {tot['new']} 인하 {tot['drop']} 내려감 {tot['gone']}")


def _recent_months(k=3):
    today = date.today()
    y, m = today.year, today.month
    out = []
    for _ in range(k):
        out.append(f"{y}{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


def cmd_trades(db, cfg, months=3):
    from monitor import molit
    key = os.environ.get("MOLIT_SERVICE_KEY") or db.get_kv("molit_key")
    if not key:
        log.warning("MOLIT_SERVICE_KEY 가 없어 실거래 조회를 건너뜁니다.")
        return
    legacy = db.get_kv("trades_baseline") is not None
    matcher = core.ComplexMatcher(db, cfg.get("trade_name_overrides"))
    # 구마다 처음엔 12개월치를 조용히 쌓아 비교 기준으로 사용 (알림 없음)
    for gu, codes in all_gus(cfg).items():
        bkey = f"trades_baseline_{gu}"
        baseline = db.get_kv(bkey) is None and not (legacy and gu in cfg["target"]["gu"])
        rows = []
        for ym in _recent_months(12 if baseline else months):
            rows += molit.fetch_month(key, codes["lawd"], ym)
        s = core.ingest_trades(db, rows, gu, cfg, matcher, baseline=baseline)
        db.set_kv(bkey, "done")
        log.info("%s 실거래 %d건 처리: %s", gu, len(rows), s)
    db.set_kv("trades_baseline", "done")
    db.set_kv("last_trades_ok", datetime.now().isoformat(timespec="seconds"))
    notify.flush_instant(db, cfg)
    dashboard.build(db, cfg)


def backfill_peaks(db, cfg, max_calls=60) -> bool:
    """최고 실거래가 계산용 과거 실거래를 조금씩 조용히 모은다. 구별로 다 모이면 peak_ready_구 표시."""
    from monitor import molit
    key = os.environ.get("MOLIT_SERVICE_KEY") or db.get_kv("molit_key")
    if not key or db.get_kv("last_trades_ok") is None:  # 키가 실제로 동작하는 게 확인된 뒤에만
        return False
    gus = {g: c for g, c in all_gus(cfg).items() if db.get_kv(f"peak_ready_{g}") is None}
    if not gus:
        return False
    since = int(cfg["urgent"].get("peak_since_year", 2019))
    today = date.today()
    # 최근 3개월은 평소 실거래 조회가 맡는다 (여기서 넣으면 새 거래 알림이 빠질 수 있음)
    months = [m for m in _recent_months((today.year - since) * 12 + today.month)][3:]
    matcher = core.ComplexMatcher(db, cfg.get("trade_name_overrides"))
    calls = 0
    for gu, codes in gus.items():
        pos = int(db.get_kv(f"peak_pos_{gu}", 0) or 0)
        todo = months[pos:pos + max_calls - calls]
        rows = []
        for ym in todo:
            rows += molit.fetch_month(key, codes["lawd"], ym)
        core.ingest_trades(db, rows, gu, cfg, matcher, baseline=True)
        calls += len(todo)
        pos += len(todo)
        db.set_kv(f"peak_pos_{gu}", pos)
        if pos >= len(months):
            db.set_kv(f"peak_ready_{gu}", "1")
            log.info("%s 최고 실거래가 준비 완료", gu)
        if calls >= max_calls:
            break
    if all(db.get_kv(f"peak_ready_{g}") for g in all_gus(cfg)):
        notify.send_telegram(f"📈 {since}년 이후 실거래를 모두 모았어요. 이제 매물마다 최고 실거래가 대비 얼마나 낮은지 표시돼요.")
    return True


def cmd_report(db, cfg):
    notify.send_telegram(notify.daily_report(db, cfg))
    path = dashboard.build(db, cfg)
    notify.send_document(path, "대시보드 (휴대폰에서 열면 급매/변동/실거래 탭으로 볼 수 있어요)")


def in_quiet(cfg):
    a, b = cfg["schedule"]["quiet_hours"]
    h = datetime.now().hour
    return a <= h < b


def cmd_watch(db, cfg):
    sch = cfg["schedule"]
    last_poll = last_trade = 0.0
    last_report = db.get_kv("last_report_date")
    if not core.target_complexes(db, cfg):
        cmd_setup(db, cfg)
    log.info("감시 시작 (Ctrl+C 로 종료)")
    while True:
        t = time.time()
        try:
            if not in_quiet(cfg):
                if t - last_poll >= sch["listing_interval_min"] * 60:
                    cmd_poll(db, cfg)
                    last_poll = time.time()
                if t - last_trade >= sch["trades_interval_min"] * 60:
                    cmd_trades(db, cfg)
                    last_trade = time.time()
            today = date.today().isoformat()
            if datetime.now().hour >= sch["daily_report_hour"] and last_report != today:
                cmd_report(db, cfg)
                last_report = today
                db.set_kv("last_report_date", today)
        except Exception as e:  # 하나 실패해도 계속 돌기
            log.exception("작업 오류: %s", e)
        time.sleep(60 + random.uniform(0, 30))


def _due(db, key, minutes):
    v = db.get_kv(key)
    return v is None or (datetime.now() - datetime.fromisoformat(v)).total_seconds() >= minutes * 60 - 120


def _just_before_report(cfg, now=None) -> bool:
    """요약 시각 직전 30분에는 새 매물 조회를 시작하지 않음 (조회가 길어져 요약이 늦어지는 것 방지)"""
    now = now or datetime.now()
    return now.hour == cfg["schedule"]["daily_report_hour"] - 1 and now.minute >= 30


def cmd_cycle(db, cfg):
    """예약실행용 1회 실행: 지금 할 차례인 작업만 하고 끝남 (서버 cron, GitHub Actions 등)."""
    from monitor.naver import NaverBlocked
    sch = cfg["schedule"]
    stamp = lambda k: db.set_kv(k, datetime.now().isoformat(timespec="seconds"))
    worked = handle_commands(db, cfg)
    fixed = core.repair_false_gone(db, cfg)
    if fixed:
        worked = True
        notify.send_telegram("🔁 <b>정정</b> 12/23에 알린 '내려감'은 네이버가 빈 목록을 준 것을 잘못 판단한 거라 모두 취소했어요. "
                             "거래완료로 보지 마세요. 정말 내려간 매물은 조회가 다시 되면 확인해서 알려드려요.")
    core.apply_exclusions(db, cfg)
    if not core.target_complexes(db, cfg) or _due(db, "last_setup", 60 * 24 * 30):
        try:
            cmd_setup(db, cfg)
            stamp("last_setup")
            worked = True
            if db.get_kv("setup_ok_alerted") is None:
                notify.send_telegram(f"✅ 단지 목록 수집 완료: 대상 단지 {len(core.target_complexes(db, cfg))}개. "
                                     "곧 첫 매물 조회를 시작해요. (첫 조회는 기준값만 저장, 다음 조회부터 변동 알림)")
                db.set_kv("setup_ok_alerted", "1")
        except NaverBlocked as e:
            log.error("단지 목록 수집 실패: %s", e)
            diag(f"네이버 단지 목록 수집 실패: {e}", "warning")
            if db.get_kv("setup_block_alerted") is None and os.environ.get("TELEGRAM_CHAT_ID"):
                notify.send_telegram("⚠️ 네이버가 이 서버의 접속을 막아 단지 목록을 못 가져왔어요.")
                db.set_kv("setup_block_alerted", "1")
    if core.target_complexes(db, cfg) and missing_extras(db, cfg) and \
            db.get_kv("extras_try") != date.today().isoformat():
        db.set_kv("extras_try", date.today().isoformat())
        try:
            setup_extras(db, cfg)
            found = [n for e in cfg.get("extra_complexes") or [] for n in e["names"]
                     if n not in missing_extras(db, cfg)]
            if found:
                notify.send_telegram(f"➕ 추가 단지 등록: {', '.join(found)}. 다음 조회부터 함께 봐요.")
        except NaverBlocked as e:
            log.warning("추가 단지 등록 실패: %s", e)
    # 아침 요약은 오래 걸리는 매물 조회(20~30분)보다 먼저 보낸다
    today = date.today().isoformat()
    if core.target_complexes(db, cfg) and datetime.now().hour >= sch["daily_report_hour"] \
            and db.get_kv("last_report_date") != today:
        if notify.send_telegram(notify.daily_report(db, cfg)):
            db.set_kv("last_report_date", today)
        worked = True
    if core.target_complexes(db, cfg) and not in_quiet(cfg) and not _just_before_report(cfg) \
            and _due(db, "last_poll_try", poll_interval(cfg, int(db.get_kv("naver_fail_streak", 0) or 0))):
        stamp("last_poll_try")
        cmd_poll(db, cfg)
        worked = True
    if core.target_complexes(db, cfg) and _due(db, "last_trades_try", sch["trades_interval_min"]):
        stamp("last_trades_try")
        try:
            cmd_trades(db, cfg)
        except Exception as e:
            log.exception("실거래 조회 실패")
            notify.send_telegram(f"⚠️ 국토부 실거래 조회 실패: {str(e)[:150]}\n"
                                 "키를 방금 받았다면 승인 반영까지 1시간쯤 걸릴 수 있어요. 6시간 뒤 다시 시도하고, "
                                 "/now 를 보내면 다음 실행 때 바로 다시 시도해요.")
        worked = True
    try:
        worked = backfill_peaks(db, cfg) or worked
    except Exception as e:  # 다음 회차에 이어서 다시 시도
        log.warning("과거 실거래 수집 실패: %s", e)
    out = os.environ.get("SITE_DIR")
    path = dashboard.build(db, cfg, os.path.join(out, "index.html") if out else None)
    log.info("대시보드: %s", path)
    if worked or db.get_kv("last_publish") is None:
        if publish_site(path, db):
            stamp("last_publish")


def publish_site(path, db_ref=None) -> bool:
    """서버에서 만든 (암호화된) 대시보드를 GitHub 저장소의 gh-pages 브랜치로 올려 웹페이지로 보이게 함."""
    import shutil
    import subprocess
    import tempfile
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("PUBLISH_REPO")
    if not token or not repo:
        return False
    if not os.environ.get("DASHBOARD_PASSWORD"):
        log.warning("DASHBOARD_PASSWORD 가 없어 공개 웹페이지에 올리지 않습니다.")
        return False
    with tempfile.TemporaryDirectory() as d:
        shutil.copy(path, os.path.join(d, "index.html"))
        open(os.path.join(d, ".nojekyll"), "w").close()
        url = os.environ.get("PUBLISH_URL") or f"https://x-access-token:{token}@github.com/{repo}.git"
        git = lambda *a: subprocess.run(["git", "-C", d, *a], capture_output=True, text=True, timeout=120)
        git("init", "-q", "-b", "gh-pages")
        git("add", "-A")
        git("-c", "user.name=monitor-bot", "-c", "user.email=monitor-bot@users.noreply.github.com",
            "commit", "-qm", "대시보드 갱신")
        r = git("push", "-q", "-f", url, "gh-pages")
        if r.returncode != 0:
            err = r.stderr.replace(token, "***")[:300]
            log.error("웹페이지 올리기 실패: %s", err)
            if db_ref and db_ref.get_kv("publish_fail_alert") != date.today().isoformat():
                db_ref.set_kv("publish_fail_alert", date.today().isoformat())
                notify.send_telegram("⚠️ 대시보드 웹페이지 올리기 실패. GitHub 토큰 권한(Gangnam-monitor 저장소, "
                                     f"Contents: Read and write)을 확인하세요.\n{err[:200]}")
            return False
    return True


def handle_commands(db, cfg) -> bool:
    """텔레그램 봇에게 보낸 명령 처리: /status, /key 국토부키, /report, /now"""
    import requests
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    try:
        off = int(db.get_kv("tg_offset", 0) or 0)
        res = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                           params={"offset": off + 1 if off else None, "timeout": 0}, timeout=20).json()
    except Exception as e:
        log.warning("텔레그램 명령 확인 실패: %s", e)
        return False
    worked = False
    for u in res.get("result", []):
        db.set_kv("tg_offset", u["update_id"])
        m = u.get("message") or {}
        text = (m.get("text") or "").strip()
        parts = text.split(None, 1)  # 공백이든 줄바꿈이든 명령과 값을 나눔
        cmd = parts[0].lower().split("@")[0] if parts else ""
        arg = parts[1] if len(parts) > 1 else ""
        from_chat = str((m.get("chat") or {}).get("id"))
        # /here 대시보드비밀번호 : 알림 받을 곳을 이 채팅(예: 가족 단톡방)으로 옮기기
        if cmd == "/here" and from_chat != str(chat):
            pw = os.environ.get("DASHBOARD_PASSWORD")
            if pw and arg.strip() == pw:
                db.set_kv("telegram_chat_id", from_chat)
                os.environ["TELEGRAM_CHAT_ID"] = from_chat
                chat = from_chat
                notify.send_telegram("✅ 이제 이 채팅방으로 급매 알림이 옵니다. 비밀번호가 보이니 이 메시지는 지워도 돼요.")
            continue
        if from_chat != str(chat):
            continue
        if cmd in ("/key", "/molit"):
            if arg.strip():
                db.set_kv("molit_key", arg.strip())
                db.x("DELETE FROM kv WHERE k='last_trades_try'")
                notify.send_telegram("🔑 국토부 키를 저장했어요. 다음 실행(10분 이내) 때 실거래 조회를 시작해요.")
            else:
                notify.send_telegram("사용법: /key 국토부일반인증키(Decoding)")
        elif cmd == "/status":
            tg = core.target_complexes(db, cfg)
            act = db.one("SELECT COUNT(*) n FROM listings WHERE status='active' AND in_scope=1")["n"]
            notify.send_telegram(
                f"📡 상태\n대상 단지 {len(tg)}개 · 조건 맞는 매물 {act}건\n"
                f"마지막 매물 조회 {db.get_kv('last_poll_ok') or '-'}\n"
                f"  └ {db.get_kv('last_poll_stats') or '-'}\n"
                f"마지막 실거래 조회 {db.get_kv('last_trades_ok') or '-'}\n"
                f"국토부 키 {'있음' if (os.environ.get('MOLIT_SERVICE_KEY') or db.get_kv('molit_key')) else '없음 (/key 로 등록)'}\n"
                f"최고 실거래가 준비 {sum(1 for g in all_gus(cfg) if db.get_kv(f'peak_ready_{g}'))}/{len(all_gus(cfg))}개 구\n"
                f"네이버 연속 실패 {db.get_kv('naver_fail_streak') or 0}회"
                + (f" ({db.get_kv('naver_problem')})" if int(db.get_kv('naver_fail_streak', 0) or 0) else "") + "\n"
                f"웹 대시보드: {'GitHub 토큰 없음' if not os.environ.get('GITHUB_TOKEN') else '마지막 게시 ' + (db.get_kv('last_publish') or '아직 없음')}")
        elif cmd == "/report":
            notify.send_telegram(notify.daily_report(db, cfg))
        elif cmd == "/now":
            db.x("DELETE FROM kv WHERE k IN ('last_poll_try','last_trades_try')")
            notify.send_telegram("🔄 다음 실행 때 바로 조회할게요.")
            worked = True
        elif text.startswith("/"):
            notify.send_telegram("명령어: /status 상태 · /report 요약 · /now 바로 조회 · /key 국토부키\n"
                                 "단톡방으로 알림 옮기기: 봇을 단톡방에 초대한 뒤 그 방에서 /here 대시보드비밀번호")
    return worked


def cmd_serve(cfg):
    import http.server
    import functools
    d = os.path.dirname(cfg["dashboard_path"])
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=d)
    print(f"http://<이 PC의 내부 IP>:8000/{os.path.basename(cfg['dashboard_path'])} 를 휴대폰에서 여세요")
    http.server.ThreadingHTTPServer(("0.0.0.0", 8000), h).serve_forever()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["setup", "poll", "trades", "report", "watch", "cycle", "serve", "demo"])
    ap.add_argument("-v", action="store_true", help="자세한 로그")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.v else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%m-%d %H:%M:%S")
    load_env()
    cfg = load_cfg()
    if a.cmd == "demo":
        from monitor.demo import run_demo
        return run_demo(cfg)
    if a.cmd == "serve":
        return cmd_serve(cfg)
    if cfg.get("paused") and a.cmd in ("cycle", "watch"):
        log.info("일시정지 상태(config.yaml paused: true): 조회·알림·웹 업로드를 하지 않음")
        return
    db = DB(cfg["db_path"])
    ensure_chat_id(db)
    {"setup": cmd_setup, "poll": cmd_poll, "trades": cmd_trades,
     "report": cmd_report, "watch": cmd_watch, "cycle": cmd_cycle}[a.cmd](db, cfg)


if __name__ == "__main__":
    main()
