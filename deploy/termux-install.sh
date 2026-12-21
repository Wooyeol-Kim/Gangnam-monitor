#!/data/data/com.termux/files/usr/bin/bash
# 강남3구 급매 모니터: 안드로이드 Termux 설치 스크립트
# 사용법 (Termux 앱에 붙여넣기):
#   bash <(curl -fsSL https://raw.githubusercontent.com/Wooyeol-Kim/Gangnam-monitor/main/deploy/termux-install.sh)
set -e
REPO="Wooyeol-Kim/Gangnam-monitor"
DIR="$HOME/gangnam-monitor"

echo "== 1/4 프로그램 설치 (5~10분) =="
yes | pkg update -y >/dev/null 2>&1 || true
pkg install -y python git python-cryptography procps >/dev/null
[ -d "$DIR/.git" ] || git clone -q "https://github.com/${REPO}" "$DIR"
cd "$DIR"
pip install -q requests PyYAML
pip install -q curl_cffi 2>/dev/null || echo "(curl_cffi 설치 안 됨: 기본 방식으로 접속합니다)"

echo
echo "== 2/4 설정값 입력 =="
ask() { local v; read -r -p "$1: " v < /dev/tty; echo "$v"; }
if [ ! -f .env ]; then
  TOKEN=$(ask "텔레그램 봇 토큰")
  PW=$(ask "대시보드 비밀번호")
  GH=$(ask "GitHub 토큰 (github_pat_..., 대시보드 웹페이지용. 없으면 엔터)")
  MOLIT=$(ask "국토부 키 (없으면 엔터, 나중에 텔레그램 /key 로 등록)")
  umask 077
  cat > .env <<ENV
TELEGRAM_BOT_TOKEN=${TOKEN}
TELEGRAM_CHAT_ID=
MOLIT_SERVICE_KEY=${MOLIT}
DASHBOARD_PASSWORD=${PW}
GITHUB_TOKEN=${GH}
PUBLISH_REPO=${REPO}
ENV
  umask 022
fi

echo
echo "== 3/4 실행 스크립트 만들기 =="
cat > "$HOME/gm-start.sh" <<'RUN'
#!/data/data/com.termux/files/usr/bin/bash
# 10분마다: 코드 업데이트 -> 할 차례인 작업 실행. 화면을 꺼도 계속 돌도록 wake-lock.
termux-wake-lock 2>/dev/null || true
cd "$HOME/gangnam-monitor"
if pgrep -f "gm-loop" >/dev/null; then echo "이미 실행 중"; exit 0; fi
nohup bash -c ': gm-loop; while true; do
  git pull -q --ff-only 2>/dev/null
  python run.py cycle >> data/monitor.log 2>&1
  tail -n 2000 data/monitor.log > data/monitor.log.tmp && mv data/monitor.log.tmp data/monitor.log
  sleep 600
done' >/dev/null 2>&1 &
echo "급매 모니터 시작됨. Termux 알림을 지우지 마세요."
RUN
chmod +x "$HOME/gm-start.sh"
mkdir -p "$HOME/.termux/boot" data
cp "$HOME/gm-start.sh" "$HOME/.termux/boot/gm-start.sh"   # Termux:Boot 앱이 있으면 폰 재부팅 후 자동 시작

echo
echo "== 4/4 시작 =="
echo "텔레그램에서 봇에게 아무 메시지나 하나 보낸 뒤 엔터를 누르세요."
read -r _ < /dev/tty
bash "$HOME/gm-start.sh"
echo
echo "완료! 30~40분 안에 텔레그램으로 '단지 목록 수집 완료' 알림이 옵니다."
echo "다시 시작할 때:  bash ~/gm-start.sh      로그 보기:  tail ~/gangnam-monitor/data/monitor.log"
