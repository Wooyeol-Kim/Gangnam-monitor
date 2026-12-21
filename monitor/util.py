import re
import statistics


def parse_price(text) -> int | None:
    """네이버 가격 문자열 -> 만원 정수.  '19억 5,000' -> 195000, '9억' -> 90000, '8,500' -> 8500"""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return int(text)
    s = str(text).replace(",", "").replace(" ", "")
    if not s:
        return None
    m = re.fullmatch(r"(?:(\d+)억)?(\d+)?", s)
    if not m or (m.group(1) is None and m.group(2) is None):
        return None
    eok = int(m.group(1) or 0)
    man = int(m.group(2) or 0)
    return eok * 10000 + man


def fmt_price(man: int | None) -> str:
    """만원 정수 -> '19억 5,000'"""
    if man is None:
        return "-"
    eok, rest = divmod(int(man), 10000)
    if eok and rest:
        return f"{eok}억 {rest:,}"
    if eok:
        return f"{eok}억"
    return f"{rest:,}"


def area_group(area_excl: float | None) -> int | None:
    """전용면적을 평형 그룹(정수 ㎡)으로. 84.97 -> 84, 59.98 -> 59"""
    if area_excl is None:
        return None
    return int(float(area_excl))


def median(values):
    vals = [v for v in values if v is not None]
    return statistics.median(vals) if vals else None


def normalize_name(name: str) -> str:
    s = re.sub(r"\(.*?\)", "", name or "")
    s = re.sub(r"[\s·\-_.,]", "", s)
    for w in ("아파트", "APT", "apt"):
        s = s.replace(w, "")
    return s.lower()
