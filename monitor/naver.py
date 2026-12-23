"""네이버 부동산(new.land.naver.com) 비공식 API 수집기.

공식 API가 아니어서 네이버가 구조를 바꾸면 고쳐야 할 수 있습니다.
- 한국 가정용 인터넷(집 PC, NAS 등)에서 돌리는 것을 권장합니다. 해외/클라우드 IP는 막히는 경우가 많습니다.
- 요청 간격을 넉넉히 두세요(기본 1.2~4초). 너무 자주 부르면 429(요청 과다)로 잠시 차단됩니다.
"""
import logging
import os
import random
import re
import time

from .util import parse_price

log = logging.getLogger(__name__)

BASE = "https://new.land.naver.com"
HEADERS = {
    "Accept": "*/*",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
    "Referer": "https://new.land.naver.com/complexes",
}


class NaverBlocked(Exception):
    pass


class NaverLand:
    def __init__(self, min_delay=1.2, max_delay=4.0):
        try:
            from curl_cffi import requests as creq  # 크롬 TLS 지문 흉내 (일반 requests는 조용히 막힘)
            self.s = creq.Session(impersonate="chrome")
        except ImportError:  # pragma: no cover
            import requests
            log.warning("curl_cffi 가 없어 일반 requests 사용 (차단될 수 있음): pip install curl_cffi")
            self.s = requests.Session()
        self.s.headers.update(HEADERS)
        self.min_delay, self.max_delay = min_delay, max_delay
        self.delay = min_delay
        self._ready = False
        self.last_status = None
        self.problem = ""   # 마지막 실패 이유 (/status, 알림용)

    def _init(self):
        try:
            r = self.s.get(BASE + "/complexes", timeout=20)
            text = r.text
            self.last_status = r.status_code
        except Exception as e:
            log.warning("네이버 첫 접속 실패: %s", e)
            text = ""
        m = re.search(r'"token"\s*:\s*"([^"]+)"', text)
        from .util import diag
        diag(f"네이버 첫 접속 HTTP {self.last_status}, 토큰 {'찾음' if m else '못 찾음'}")
        if m:
            self.s.headers["authorization"] = f"Bearer {m.group(1)}"
        else:
            log.warning("네이버 토큰을 찾지 못함. 토큰 없이 시도합니다.")
        cookie = os.environ.get("NAVER_LAND_COOKIE")
        if cookie:
            self.s.headers["Cookie"] = cookie
        self._ready = True
        time.sleep(2)

    def get(self, path, params=None, retries=3):
        if not self._ready:
            self._init()
        for attempt in range(retries):
            time.sleep(self.delay + random.uniform(0, 0.4))
            try:
                r = self.s.get(BASE + path, params=params, timeout=20)
            except Exception as e:  # 네트워크 오류
                self.last_status = None
                self.problem = f"접속 실패({type(e).__name__})"
                log.warning("요청 오류 %s: %s", path, e)
                time.sleep(2 ** attempt * 2)
                continue
            self.last_status = r.status_code
            if r.status_code == 200:
                try:
                    data = r.json()
                except ValueError:
                    # 로그인/차단 페이지(HTML)가 오는 경우: 토큰 재발급 후 재시도
                    log.warning("JSON 아님(차단 의심) %s", path)
                    self.problem = "매물 대신 웹페이지가 옴(HTTP 200)"
                    self._ready = False
                    self._init()
                    continue
                self.delay = max(self.min_delay, self.delay * 0.95)
                return data
            self.problem = f"HTTP {r.status_code}" + (" 요청이 너무 많음" if r.status_code == 429 else "")
            if r.status_code == 401:
                self._init()
                continue
            if r.status_code == 429:
                self.delay = min(self.max_delay, self.delay * 1.5)
                wait = 2 ** attempt * 15
                log.warning("429 요청 과다. %ss 대기", wait)
                time.sleep(wait)
                continue
            if r.status_code == 404:
                return None
            log.warning("HTTP %s %s", r.status_code, path)
            time.sleep(2 ** attempt * 2)
        raise NaverBlocked(f"반복 실패: {path} (마지막 HTTP {self.last_status})")

    # ---- 지역/단지 ----
    def dongs(self, gu_cortar: str) -> list[dict]:
        data = self.get("/api/regions/list", {"cortarNo": gu_cortar}) or {}
        return data.get("regionList", [])

    def complexes_in_dong(self, dong_cortar: str) -> list[dict]:
        data = self.get(
            "/api/regions/complexes",
            {"cortarNo": dong_cortar, "realEstateType": "APT", "order": ""},
        ) or {}
        return data.get("complexList", [])

    # ---- 매물 ----
    def articles(self, complex_no: str, max_pages=30, stop_price=None) -> tuple[list[dict], bool, int | None]:
        """단지의 아파트 매매 매물을 싼 순서로 받는다 (같은 집 중복 등록은 묶어서).

        돌려주는 값: (매물, 정상적으로 다 받았는지, 어느 가격까지 받았는지[None=전부])
        stop_price 를 주면 그 가격을 넘는 쪽에서 멈춰 요청 수를 줄인다.
        다 받지 못했으면(빈 응답, 형식 이상, 페이지 한도) 못 본 매물을 '내려감'으로 판단하면 안 된다."""
        out, page, prices = [], 1, []
        while page <= max_pages:
            data = self.get(
                f"/api/articles/complex/{complex_no}",
                {
                    "realEstateType": "APT",
                    "tradeType": "A1",
                    "complexNo": complex_no,
                    "sameAddressGroup": "true",
                    "order": "prc",
                    "type": "list",
                    "page": page,
                },
            )
            if not isinstance(data, dict) or not isinstance(data.get("articleList"), list):
                keys = ",".join(sorted(data)[:5]) if isinstance(data, dict) else "빈 응답"
                self.problem = f"매물 목록이 없는 응답(HTTP {self.last_status}, {keys})"
                log.warning("단지 %s %d쪽: %s", complex_no, page, self.problem)
                return out, False, None
            items = data["articleList"]
            out.extend(items)
            if "isMoreData" not in data:
                self.problem = "다음 쪽 여부가 없는 응답"
                return out, False, None
            if not data["isMoreData"]:
                return out, True, None
            if not items:
                self.problem = "중간에 빈 쪽"
                return out, False, None
            new = [parse_price(a.get("dealOrWarrantPrc")) for a in items]
            prices += new
            # 정말 싼 순서로 왔을 때만 멈춘다
            if stop_price and None not in prices and prices == sorted(prices) and new[0] > stop_price:
                return out, True, prices[-1]
            page += 1
        return out, False, None


def article_url(article_no: str, complex_no: str | None = None) -> str:
    if complex_no:
        return f"https://new.land.naver.com/complexes/{complex_no}?articleNo={article_no}"
    return f"https://m.land.naver.com/article/info/{article_no}"
