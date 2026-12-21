#!/bin/bash
# ============================================================
#  강남3구 급매 모니터: 오라클 클라우드 서버 자동 설치 스크립트
#  서버(인스턴스) 만들 때 "Cloud-init 스크립트" 칸에 통째로 붙여넣기.
#  아래 따옴표 안의 값만 채우세요. 나머지는 건드리지 않아도 됩니다.
# ============================================================
TELEGRAM_BOT_TOKEN="여기에_텔레그램_봇_토큰"
DASHBOARD_PASSWORD="여기에_대시보드_비밀번호"
GITHUB_TOKEN="여기에_깃허브_토큰"
MOLIT_SERVICE_KEY=""      # 국토부 키. 비워두고 나중에 텔레그램에서 /key 키값 으로 등록해도 됨
TELEGRAM_CHAT_ID=""       # 비워두면 봇에게 보낸 메시지로 자동 확인
REPO="Wooyeol-Kim/Gangnam-monitor"
# ============================================================

exec > /var/log/gangnam-install.log 2>&1
set -x
DIR=/opt/gangnam-monitor
tg() { curl -s -m 20 "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
        --data-urlencode "chat_id=${CHAT}" --data-urlencode "text=$1" >/dev/null || true; }

timedatectl set-timezone Asia/Seoul
export DEBIAN_FRONTEND=noninteractive
APT="apt-get -o DPkg::Lock::Timeout=900 -y"
$APT update
$APT install git python3-venv python3-pip curl

git clone "https://github.com/${REPO}" "$DIR"
cd "$DIR"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

umask 077
cat > .env <<ENV
TELEGRAM_BOT_TOKEN=${TELEGRAM_BOT_TOKEN}
TELEGRAM_CHAT_ID=${TELEGRAM_CHAT_ID}
MOLIT_SERVICE_KEY=${MOLIT_SERVICE_KEY}
DASHBOARD_PASSWORD=${DASHBOARD_PASSWORD}
GITHUB_TOKEN=${GITHUB_TOKEN}
PUBLISH_REPO=${REPO}
ENV
umask 022

# 10분마다: 코드 업데이트 받기 -> 할 차례인 작업 실행 (조회 주기는 config.yaml)
cat > /etc/cron.d/gangnam-monitor <<CRON
SHELL=/bin/bash
*/10 * * * * root cd $DIR && flock -n /tmp/gangnam.lock bash -c 'git pull -q --ff-only; .venv/bin/pip install -q -r requirements.txt; .venv/bin/python run.py cycle' >> /var/log/gangnam-monitor.log 2>&1
CRON
cat > /etc/logrotate.d/gangnam-monitor <<ROT
/var/log/gangnam-monitor.log { weekly rotate 4 compress missingok notifempty }
ROT

# 설치 완료 알림 + 첫 실행 (단지 목록 수집 20~40분)
CHAT="$TELEGRAM_CHAT_ID"
if [ -z "$CHAT" ]; then
  CHAT=$(curl -s -m 20 "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/getUpdates" | .venv/bin/python -c \
    "import sys,json;r=json.load(sys.stdin).get('result',[]);print(next((str(u['message']['chat']['id']) for u in reversed(r) if 'message' in u),''))")
fi
tg "🖥️ 오라클 서버 설치 완료. 지금 단지 목록을 모으는 중이에요(20~40분). 끝나면 다시 알려드릴게요."
flock -n /tmp/gangnam.lock .venv/bin/python run.py cycle >> /var/log/gangnam-monitor.log 2>&1 &
