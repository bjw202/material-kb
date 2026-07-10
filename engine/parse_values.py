"""value_raw → 구조화 수치 (ARCHITECTURE §2 d단계, §4). 결정적. 순수 함수.

원문(value_raw)은 한 글자도 고치지 않고 파생 필드만 만든다:
  value / value_min / value_max / value_sd / value_qualifier + parse_ok + flags
단위 변환 헬퍼(convert)와 범위 점검(check_range)도 여기 둔다(units.yaml 계수 사용).

오염 대응(ARCHITECTURE §0 lever ②):
  - "1.2×104"처럼 ×10 뒤 평문 지수는 복구 가능 → value=1.2e4 + flag superscript_recovered.
  - 맨 숫자가 10으로 시작하는 3~4자리("104","1015")가 property range_hint 밖이면
    → flag superscript_loss_candidate. 판정 불가면 플래그 없음(과탐지 억제).

CLI:  uv run python engine/parse_values.py "35 ± 3"
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from dataclasses import dataclass, field

from engine.domain_config import load_properties
from engine.units import get_registry as _get_unit_registry

# 유니코드 위첨자 → ASCII.
_SUP = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5",
        "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9", "⁻": "-", "⁺": "+"}

# 결측·비수치 표기 (parse_ok=False).
_NULLISH = {"", "-", "–", "—", "n/a", "na", "n.d.", "nd", "n.m.", "--",
            "not measured", "not determined", "tbd", "/", "±"}

_NUM = r"[-+]?\d+(?:\.\d+)?"
# 대문자 X도 곱셈기호다 — 실제 논문이 "6.8 X 10⁵ S/m"처럼 흔히 쓴다. 빠뜨리면 지수가
# 플래그 없이 소실된다(value=6.8). 소문자만 허용하던 시절의 회귀는 test_parse_values 참조.
_MULT = r"[×xX*·∙]"

# 정상 유니코드 위첨자 지수: (가수)?(×)?10⁴
_SUP_EXP_RE = re.compile(rf"({_NUM})?\s*{_MULT}?\s*10\s*([⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺]+)")
# 캐럿 지수: 1.2×10^4, 10^-5
_CARET_EXP_RE = re.compile(rf"({_NUM})?\s*{_MULT}?\s*10\s*\^\s*(-?\d+)")
# 위첨자 소실(복구 대상): 1.2×104, 1.2×10-5  (^도 위첨자도 없이 ×10 뒤 평문 지수)
_LOST_EXP_RE = re.compile(rf"({_NUM})\s*{_MULT}\s*10(-?\d+)")

_RANGE_RE = re.compile(rf"({_NUM})\s*(?:–|—|-|~|to)\s*({_NUM})")
_PM_RE = re.compile(rf"({_NUM})\s*(?:±|\+/-|\+-)\s*({_NUM})")
_QUAL_RE = re.compile(rf"^\s*(<|>|≤|≥|~|≈|approx\.?|ca\.?)\s*({_NUM})", re.IGNORECASE)
_PAREN_RE = re.compile(rf"({_NUM})\s*\(\s*({_NUM})\s*\)")
_BARE_10_RE = re.compile(r"^10\d{1,2}$")   # "104","1015" (3~4자리, 10으로 시작)


@dataclass
class ParsedValue:
    value: float | None = None
    value_min: float | None = None
    value_max: float | None = None
    value_sd: float | None = None
    value_qualifier: str | None = None   # None | "<" | ">" | "~"
    parse_ok: bool = False
    unit_in_cell: str | None = None
    flags: list[str] = field(default_factory=list)

    # 파이프라인 하위 호환 별칭.
    @property
    def is_numeric(self) -> bool:
        return self.parse_ok

    def to_dict(self) -> dict:
        return {
            "value": self.value,
            "value_min": self.value_min,
            "value_max": self.value_max,
            "value_sd": self.value_sd,
            "value_qualifier": self.value_qualifier,
            "parse_ok": self.parse_ok,
            "flags": list(self.flags),
        }


def _to_float(tok: str | None) -> float | None:
    if tok is None:
        return None
    try:
        return float(tok.replace(" ", ""))
    except (ValueError, TypeError):
        return None


def _normalize_exponents(text: str) -> tuple[str, list[str]]:
    """지수 표기를 float 파싱 가능한 e표기로. (정규화 텍스트, flags) 반환."""
    flags: list[str] = []

    def sup_repl(m):
        mant = m.group(1) if m.group(1) is not None else "1"
        digits = "".join(_SUP.get(c, "") for c in m.group(2))
        return f"{mant}e{digits}"

    def caret_repl(m):
        mant = m.group(1) if m.group(1) is not None else "1"
        return f"{mant}e{m.group(2)}"

    def lost_repl(m):
        flags.append("superscript_recovered")
        return f"{m.group(1)}e{m.group(2)}"

    text = _SUP_EXP_RE.sub(sup_repl, text)
    text = _CARET_EXP_RE.sub(caret_repl, text)
    text = _LOST_EXP_RE.sub(lost_repl, text)
    return text, flags


def parse_value(value_raw: str, property_id: str | None = None,
                unit: str | None = None) -> ParsedValue:
    """value_raw → ParsedValue. property_id·unit을 주면 범위 기반 오염 후보도 판정."""
    pv = ParsedValue()
    if value_raw is None:
        return pv
    raw = value_raw.strip()
    if raw.casefold() in _NULLISH or not raw:
        return pv

    # 단위 표기 셀 가드: "g/cm3"에서 3을 값으로 뽑는 오추출 방지 (parse_ok=False).
    if _get_unit_registry().looks_like_unit(raw):
        pv.flags.append("unit_like_cell")
        return pv

    pv.unit_in_cell = _extract_unit(raw)

    # NFC + 지수 정규화(위첨자/캐럿/소실복구).
    text = unicodedata.normalize("NFC", raw)
    text, exp_flags = _normalize_exponents(text)
    pv.flags.extend(exp_flags)
    # 천 단위 콤마 제거: "1,250" → "1250".
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text)

    paren = _PAREN_RE.search(text)

    # 1) 불확도 ±
    m = _PM_RE.search(text)
    if m:
        pv.value = _to_float(m.group(1))
        pv.value_sd = _to_float(m.group(2))
        pv.parse_ok = pv.value is not None
    # 2) 한정자 <,>,~,≈,approx
    elif (m := _QUAL_RE.match(text)):
        q = m.group(1).lower()
        pv.value_qualifier = {"≤": "<", "≥": ">", "≈": "~", "approx": "~",
                              "approx.": "~", "ca": "~", "ca.": "~"}.get(
            q, q if q in "<>~" else "~")
        pv.value = _to_float(m.group(2))
        pv.parse_ok = pv.value is not None
    # 3) 범위 (뭉개지 않음: min/max 유지, value 비움)
    elif (m := _RANGE_RE.search(text)) and _to_float(m.group(1)) != _to_float(m.group(2)):
        lo, hi = _to_float(m.group(1)), _to_float(m.group(2))
        if lo is not None and hi is not None:
            pv.value_min, pv.value_max = min(lo, hi), max(lo, hi)
            pv.parse_ok = True
    # 4) 괄호 병기 "62 (9.0)" → 주값만, 플래그
    elif paren:
        pv.value = _to_float(paren.group(1))
        pv.parse_ok = pv.value is not None
        pv.flags.append("parenthetical_value")
    # 5) 단일 수치(지수 포함)
    else:
        nums = re.findall(rf"{_NUM}(?:[eE][-+]?\d+)?", text)
        if nums:
            pv.value = _to_float(nums[0])
            pv.parse_ok = pv.value is not None

    # 범위 기반 위첨자 소실 후보: 맨 숫자 "104"/"1015" + range_hint 밖.
    if property_id and _BARE_10_RE.match(raw) and pv.value is not None:
        vnorm, _u = (convert(pv.value, unit, _dimension_of(property_id))
                     if unit else (pv.value, None))
        if vnorm is not None and check_range(vnorm, property_id) is False:
            pv.flags.append("superscript_loss_candidate")

    return pv


def _extract_unit(raw: str) -> str | None:
    """셀 끝에 붙은 단위 토큰 추출(없으면 None). 매칭은 units.py가 한다."""
    tail = re.sub(rf"^.*?{_NUM}", "", raw, count=1)
    tail = re.split(r"[±~]|to\b", tail)[0].strip(" ()[]")
    # E-지수 꼬리("E4","e-5")는 단위가 아니다.
    if re.fullmatch(r"[eE][-+]?\d+", tail):
        return None
    if tail and re.search(r"[A-Za-zΩµμ%°]", tail):
        return tail
    return None


# ── 단위 변환·범위 헬퍼 ────────────────────────────────────────────────
def convert(value: float | None, unit_str: str | None,
            dimension: str | None = None) -> tuple[float | None, str | None]:
    """(value, unit_str, dimension) → (value_normalized, unit_normalized).

    units.yaml factor/offset로 계산. 별칭 매칭(공백·중점 변형 casefold).
    미지 단위 또는 차원 불일치는 (None, None).
    """
    if value is None or not unit_str:
        return None, None
    vnorm, canon_unit, _dim = _get_unit_registry().normalize_value(
        value, unit_str, expected_dimension=dimension)
    if canon_unit is None:
        return None, None
    return vnorm, canon_unit


def _dimension_of(property_id: str | None) -> str | None:
    if not property_id:
        return None
    return load_properties().get(property_id, {}).get("dimension")


def check_range(value_normalized: float | None, property_id: str) -> bool | None:
    """정규화 값이 property_id의 value_range_hint 안이면 True, 밖이면 False, hint 없으면 None.

    superscript_loss_candidate 판정용 — 호출부가 이미 '10 접두 3~4자리' 같은 강한 패턴
    게이트를 통과시킨 뒤에만 쓰므로 여기선 엄격히(범위 밖=False) 본다.
    """
    if value_normalized is None:
        return None
    hint = load_properties().get(property_id, {}).get("value_range_hint")
    if not hint:
        return None
    lo, hi = hint
    return lo <= value_normalized <= hi


def main() -> int:
    ap = argparse.ArgumentParser(description="value_raw 수치 분해")
    ap.add_argument("value_raw")
    ap.add_argument("--property", default=None, help="range 기반 오염판정용 물성 id")
    ap.add_argument("--unit", default=None)
    args = ap.parse_args()
    pv = parse_value(args.value_raw, property_id=args.property, unit=args.unit)
    out = pv.to_dict()
    out["unit_in_cell"] = pv.unit_in_cell
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
