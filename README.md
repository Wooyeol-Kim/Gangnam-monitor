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

## 휴대폰만으로 쓰기 (GitHub 무료 자동실행 + 웹 대시보드) ← 권장
PC를 켜둘 필요 없이 GitHub 서버가 1시간마다 대신 조회하고, 결과는 비밀번호로 잠긴 웹페이지와 텔레그램으로 봅니다.

1. **텔레그램 봇** 만들기
   - 텔레그램에서 `@BotFather` → `/newbot` → 이름 입력 → 받은 **토큰** 복사
   - 만든 봇에게 아무 메시지나 보낸 뒤 `https://api.telegram.org/bot<토큰>/getUpdates` 를 열어 `"chat":{"id":숫자` 의 **숫자** 복사
2. **국토부 실거래 API 키**: https://www.data.go.kr/data/15126468/openapi.do → 활용신청 → 마이페이지의 "일반 인증키(Decoding)"
3. **GitHub 저장소**에 이 폴더 전체 업로드 (Claude가 대신 해드릴 수 있음)
4. 저장소 **Settings → Secrets and variables → Actions → New repository secret** 에 아래 4개 등록
   | 이름 | 값 |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | 1번 토큰 |
   | `TELEGRAM_CHAT_ID` | 1번 숫자 |
   | `MOLIT_SERVICE_KEY` | 2번 키 |
   | `DASHBOARD_PASSWORD` | 대시보드 비밀번호 (직접 정하기) |
5. **Settings → Pages → Source** 를 `GitHub Actions` 로
6. **Actions 탭 → 급매 모니터 → Run workflow** 로 첫 실행 (단지 목록 수집 때문에 첫 회는 20~40분)
7. 끝나면 `https://<GitHub아이디>.github.io/<저장소이름>/` 을 휴대폰에서 열고 비밀번호 입력
   → 공유 버튼 → **홈 화면에 추가** 하면 앱처럼 쓸 수 있어요. 비밀번호는 그 폰에 기억됩니다.

참고
- 웹페이지는 공개 주소지만 내용은 비밀번호로 암호화돼 있어 비밀번호 없이는 못 봅니다. 매물 DB는 저장소에 올라가지 않습니다.
- 매시 실행은 GitHub 사정으로 몇 분~수십 분 늦어질 수 있습니다.
- **네이버가 GitHub(해외) 서버를 막을 수 있습니다.** 그러면 텔레그램으로 "네이버 매물 조회가 막히고 있어요" 알림이 옵니다.
  이때는 아래 '한국 서버로 옮기기'를 하세요.

## 한국 서버로 옮기기 (네이버가 GitHub를 막을 때)
오라클 클라우드 무료 서버(서울/춘천 리전, Always Free)에서 같은 코드를 돌립니다.
1. oracle.com/cloud/free 가입 (카드 인증만, 무료 범위에선 과금 없음), 홈 리전을 Seoul 또는 Chuncheon 으로
2. Ubuntu VM 생성 후 SSH 접속, 이 폴더를 올리고 `pip install -r requirements.txt`, `.env` 작성(아래 PC 방식과 동일)
3. `nohup python3 run.py watch &` 로 상시 실행, 대시보드는 `python3 run.py serve` (방화벽에서 8000 포트 열기)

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
- **429 / JSON 아님 경고가 계속**: 네이버가 요청을 잠시 막은 것. `config.yaml` 의 `listing_interval_min` 을 늘리고 `min_delay` 를 2~3초로.
  그래도 안 되면 PC 브라우저로 new.land.naver.com 접속 → 개발자도구 → 네트워크에서 쿠키를 복사해 `.env` 의 `NAVER_LAND_COOKIE` 에.
- **실거래가 특정 단지에 안 붙음**: 국토부 단지명과 네이버 단지명이 다른 경우. `config.yaml` 의 `trade_name_overrides` 에 `"국토부단지명": "네이버단지번호"` 추가.
- 네이버가 사이트 구조를 바꾸면 `monitor/naver.py` 수정이 필요할 수 있습니다.

## 주의
네이버 부동산은 공식 API를 제공하지 않습니다. 개인 참고용으로, 요청 간격을 지켜 적은 양만 조회하세요.
데이터는 개인 PC의 `data/monitor.db` 에만 저장됩니다.
