"""국토교통부 아파트 매매 실거래가 상세 자료 (공공데이터포털, 공식 API).

아실·호갱노노가 보여주는 실거래가도 이 데이터가 원천입니다.
키 발급: https://www.data.go.kr/data/15126468/openapi.do  (활용신청 -> 일반 인증키(Decoding) 사용)
계약 후 30일 이내 신고되므로 '계약완료'가 반영되기까지 며칠~한 달 늦을 수 있습니다.
"""
import logging
import xml.etree.ElementTree as ET

import requests

log = logging.getLogger(__name__)

URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"


def _t(item, tag):
    el = item.find(tag)
    return el.text.strip() if el is not None and el.text else None


def parse_items(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    code = root.findtext(".//resultCode")
    if code not in (None, "00", "000"):
        raise RuntimeError(f"국토부 API 오류 {code}: {root.findtext('.//resultMsg')}")
    rows = []
    for it in root.iter("item"):
        y, m, d = _t(it, "dealYear"), _t(it, "dealMonth"), _t(it, "dealDay")
        price = _t(it, "dealAmount")
        rows.append({
            "apt_name": _t(it, "aptNm"),
            "apt_seq": _t(it, "aptSeq"),
            "dong": _t(it, "umdNm"),
            "jibun": _t(it, "jibun"),
            "area_excl": float(_t(it, "excluUseAr") or 0),
            "floor": _t(it, "floor"),
            "price": int(price.replace(",", "")) if price else None,
            "deal_date": f"{int(y):04d}-{int(m):02d}-{int(d):02d}" if y and m and d else None,
            "cancelled": 1 if (_t(it, "cdealType") or "").upper() == "O" else 0,
            "cancel_date": _t(it, "cdealDay"),
            "dealing_type": _t(it, "dealingGbn"),  # 중개거래/직거래
            "build_year": _t(it, "buildYear"),
        })
    return rows


def fetch_month(service_key: str, lawd_cd: str, ym: str) -> list[dict]:
    rows, page = [], 1
    while True:
        r = requests.get(URL, params={
            "serviceKey": service_key, "LAWD_CD": lawd_cd, "DEAL_YMD": ym,
            "pageNo": page, "numOfRows": 1000,
        }, timeout=30)
        r.raise_for_status()
        items = parse_items(r.text)
        rows.extend(items)
        if len(items) < 1000:
            break
        page += 1
    return rows
