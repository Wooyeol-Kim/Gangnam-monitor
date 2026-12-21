# 강남3구 급매물 모니터

강남·서초·송파 **500세대 이상 단지**의 **전용 85㎡ 이하 · 20억 이하** 아파트 매매 매물을 주기적으로 조회해서
급매 / 가격인하 / 매물 내려감(거래완료 추정) / 실거래 신고 / 거래 해제를 **텔레그램으로 휴대폰에 알려주고**,
매일 아침 매물동향 요약과 모바일 대시보드를 보내줍니다.

## 데이터 출처
| 항목 | 출처 | 비고 |
|---|---|---|
| 매물·호가·가격변동 | 네이버 부동산 (비공식 API) | 집 PC 등 한국 인터넷에서 실행해야 안정적. 해외·클라우드 서버는 차단되는 경우가 많음 |
| 계약완료(실거래)·해제 | 국토교통부 실거래가 공개 API (공식) | 아실·호갱노노의 실거래가도 같은 데이터. 계약 후 최대 30일 늦게 반영 |
| 계약완료(빠른 추정) | 네이버 매물이 사라진 것 | 거래완료가 아니라 단순 철회일 수도 있음 |

아실·호갱노노는 공개 API가 없고 자체 매물 데이터도 대부분 네이버 등에서 가져오므로 별도로 긁지 않습니다.

## 급매 판정 (config.yaml 에서 조정)
- 같은 단지·같은 평형 현재 호가 중위값보다 **7% 이상** 싼 매물
- 최근 6개월 같은 평형 실거래 중위값보다 **3% 이상** 싼 매물
- 설명에 "급매/급처/가격조정" 등 키워드
- 기존 매물 가격 인하는 별도 알림

## 오라클 서울 무료 서버로 운영하기 (권장, 휴대폰으로 설치 가능)
네이버가 GitHub 같은 해외 서버는 막아서, 한국에 있는 오라클 무료 서버가 10분마다 일을 하고
결과는 텔레그램과 웹페이지(`https://wooyeol-kim.github.io/Gangnam-monitor/`)로 봅니다.

### 준비물 3가지
1. **텔레그램 봇 토큰**: `@BotFather` → `/newbot` 으로 만든 토큰. 설치 직전에 봇에게 아무 메시지나 한 번 보내 두기
2. **대시보드 비밀번호**: 직접 정하기
3. **GitHub 토큰** (서버가 웹페이지를 올릴 때 사용)
   - https://github.com/settings/personal-access-tokens/new
   - Token name 아무거나, Expiration 은 가장 길게
   - Repository access → Only select repositories → `Gangnam-monitor`
   - Permissions → Repository permissions → **Contents: Read and write**
   - Generate token → `github_pat_...` 복사

### 서버 만들기
1. https://signup.cloud.oracle.com 가입. Home Region 을 **South Korea Central (Seoul)** 또는 **South Korea North (Chuncheon)** 로 (나중에 못 바꿈)
2. 메뉴 → Compute → Instances → **Create instance**
   - Image: **Canonical Ubuntu** (22.04 또는 24.04)
   - Shape: **VM.Standard.E2.1.Micro** (Always Free) — 또는 Ampere A1 (자리가 없으면 Micro 로)
   - SSH keys: "Save private key" 로 받아만 두기 (안 써도 됨)
   - 아래 **Show advanced options → Management → Initialization script → Paste cloud-init script** 에
     `deploy/oracle-cloud-init.sh` 내용을 붙여넣고 맨 위 3칸(토큰/비밀번호/깃허브토큰)을 채우기
3. Create. 5~10분 뒤 텔레그램으로 "🖥️ 오라클 서버 설치 완료" 가 오고, 20~40분 뒤 "✅ 단지 목록 수집 완료" 가 옵니다.
4. GitHub 저장소 **Settings → Pages → Source: Deploy from a branch → `gh-pages` / `(root)`** → Save
   (gh-pages 는 서버가 첫 실행을 마치면 생김)

### 텔레그램 명령어 (봇에게 보내기)
- `/status` 서버 상태 · `/report` 매물동향 요약 · `/now` 바로 조회
- `/key 국토부키` 국토부 실거래 키 등록 (나중에 키가 나오면)

코드는 서버가 10분마다 이 저장소에서 자동으로 업데이트 받습니다.

## GitHub Actions (테스트용)
네이버가 GitHub 서버를 막아서 운영용으로는 쓰지 않습니다. Actions 탭에서 수동 실행만 가능합니다.

## PC에서 쓰기 (선택)
1. 파이썬 3.10 이상 설치, 이 폴더에서 `pip install -r requirements.txt`
2. `.env.example` 을 `.env` 로 복사하고 위 텔레그램/국토부 값 입력 (`DASHBOARD_PASSWORD` 는 선택)

3. 실행
   - `python run.py demo` : 가짜 데이터로 알림·대시보드 미리보기
   - `python run.py setup` : 강남3구 단지 목록 수집 (처음 1번)
   - `python run.py watch` : 켜두면 1시간마다 매물, 6시간마다 실거래 조회 + 매일 8시 요약 (Windows는 start_windows.bat)
   - `python run.py serve` : 집 와이파이에서 휴대폰으로 `http://PC내부IP:8000/dashboard.html`

첫 조회는 기준선만 저장하고 알림을 보내지 않습니다. 두 번째 조회부터 변화가 알림으로 옵니다.

## 자주 생기는 문제
- **텔레그램 알림이 안 옴**: 봇에게 메시지를 보낸 뒤 `/status` 를 보내 보세요. 그래도 답이 없으면 서버 설치 때 넣은 토큰을 확인하세요.
- **429 / JSON 아님 경고가 계속**: 네이버가 요청을 잠시 막은 것. `config.yaml` 의 `listing_interval_min` 을 늘리고 `min_delay` 를 2~3초로.
  그래도 안 되면 PC 브라우저로 new.land.naver.com 접속 → 개발자도구 → 네트워크에서 쿠키를 복사해 `.env` 의 `NAVER_LAND_COOKIE` 에.
- **실거래가 특정 단지에 안 붙음**: 국토부 단지명과 네이버 단지명이 다른 경우. `config.yaml` 의 `trade_name_overrides` 에 `"국토부단지명": "네이버단지번호"` 추가.
- 네이버가 사이트 구조를 바꾸면 `monitor/naver.py` 수정이 필요할 수 있습니다.

## 주의
네이버 부동산은 공식 API를 제공하지 않습니다. 개인 참고용으로, 요청 간격을 지켜 적은 양만 조회하세요.
데이터는 개인 PC의 `data/monitor.db` 에만 저장됩니다.
