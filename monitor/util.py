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


def diag(msg: str, level: str = "notice"):
    """GitHub Actions 실행 화면(요약)에 진단 메시지 표시. 비밀값은 절대 넣지 말 것."""
    import os
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::{level} title=진단::{msg}", flush=True)
    else:
        print(f"[진단] {msg}", flush=True)


def highlights(text: str, keywords) -> list[str]:
    """띄어쓰기를 무시하고 강조 키워드 찾기. '집주인 근저당' 처럼 써도 잡힘."""
    t = (text or "").replace(" ", "")
    found = [k for k in keywords or [] if k.replace(" ", "") in t]
    # '집주인근저당'이 잡혔으면 '근저당'은 중복이라 뺌
    return [k for k in found if not any(k != o and k in o for o in found)]
