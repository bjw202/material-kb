"""단위 정규화·변환 (ARCHITECTURE §4). config/units.yaml 계수로 코드가 계산한다.

변환 규약: value_canonical = value_raw * factor + offset  (offset은 온도에만 유효).
파싱은 casefold + 공백/특수문자 정규화 후 alias 매칭.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
UNITS_PATH = REPO_ROOT / "config" / "units.yaml"

# 파싱 정규화: 위첨자 지수를 ASCII로, 유사 기호를 통일.
_UNIT_NORMALIZE = {
    "⁻": "-", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "·": " ", "∙": " ", "•": " ", "×": "x",
    "Ω": "ohm", "μ": "u", "µ": "u", "℃": "c", "℉": "f",
    "^": "", "(": "", ")": "", "[": "", "]": "",
}


def _normalize_unit_token(s: str) -> str:
    """단위 문자열을 매칭용 정규형으로: casefold + 기호 통일 + 공백 제거."""
    s = s.strip()
    for a, b in _UNIT_NORMALIZE.items():
        s = s.replace(a, b)
    s = s.replace("°", "")           # 도 기호 제거 (degC/degF는 아래서 처리)
    s = re.sub(r"\s+", "", s)
    return s.casefold()


class UnitRegistry:
    """units.yaml을 로드해 (dimension별) 단위 파싱·변환을 제공."""

    def __init__(self, units_path: Path = UNITS_PATH):
        data = yaml.safe_load(units_path.read_text(encoding="utf-8"))
        self.dimensions: dict = data["dimensions"]
        # 전역 alias(정규형) → (dimension, canonical_label, factor, offset). 첫 정의 우선.
        self._alias_index: dict[str, tuple[str, str, float, float]] = {}
        # 차원별 alias 맵 — 같은 표기(GPa 등)가 여러 차원에 겹칠 때 차원으로 구분.
        self._by_dim: dict[str, dict[str, tuple[str, str, float, float]]] = {}
        for dim, dspec in self.dimensions.items():
            self._by_dim[dim] = {}
            for unit_label, uspec in dspec["units"].items():
                factor = float(uspec.get("factor", 1.0))
                offset = float(uspec.get("offset", 0.0))
                entry = (dim, unit_label, factor, offset)
                for alias in uspec.get("aliases", []) + [unit_label]:
                    key = _normalize_unit_token(alias)
                    if not key:
                        continue
                    self._by_dim[dim].setdefault(key, entry)
                    self._alias_index.setdefault(key, entry)

    def canonical_unit(self, dimension: str) -> str:
        return self.dimensions[dimension]["canonical_unit"]

    def resolve(self, unit_str: str, dimension: str | None = None
                ) -> tuple[str, str, float, float] | None:
        """단위 문자열 → (dimension, canonical_label, factor, offset). 미인식은 None.

        dimension이 주어지면 그 차원 안에서 먼저 찾는다(GPa가 stress/modulus에 겹치는
        모호성 해소). 없으면 전역 첫 정의.
        """
        if not unit_str:
            return None
        key = _normalize_unit_token(unit_str)
        if dimension is not None and dimension in self._by_dim:
            hit = self._by_dim[dimension].get(key)
            if hit is not None:
                return hit
        return self._alias_index.get(key)

    def looks_like_unit(self, cell: str) -> bool:
        """셀 원문이 값이 아니라 단위 표기로 보이면 True (단위 헤더행 탐지·오추출 방지).

        결정적 판정: (1) units.yaml 별칭에 정확 매칭되거나, (2) 독립 수치가 없고
        단위 시그니처(문자에 붙은 지수 'cm3'/'m2', 또는 슬래시가 있는 단위류 'J/gK')를
        가질 때. 독립 수치(맨앞·비문자 뒤 숫자)가 있으면 값 셀로 보고 False.
        """
        s = (cell or "").strip()
        if not s:
            return False
        if self.resolve(s) is not None:
            return True
        # 독립 수치(문자에 붙지 않은 숫자)가 있으면 값 셀 — 단위 아님.
        if re.search(r"(?<![A-Za-z])\d", s):
            return False
        if not re.search(r"[A-Za-z]", s):
            return False
        # 단위성 문자만으로 구성되고, 문자-숫자 결합(cm3) 또는 슬래시(J/gK)를 가짐.
        if re.fullmatch(r"[A-Za-z0-9%°µΩ·/().\-\s^]+", s) and (
                re.search(r"[A-Za-z]\d", s) or "/" in s):
            return True
        return False

    def normalize_value(
        self, value: float, unit_str: str, *, expected_dimension: str | None = None
    ) -> tuple[float | None, str | None, str | None]:
        """value+unit → (value_canonical, canonical_unit, dimension).

        인식 실패 시 (None, None, None). expected_dimension이 주어졌는데 단위가
        다른 차원이면 변환하지 않고 (None, None, dimension) 로 불일치를 알린다.
        """
        resolved = self.resolve(unit_str, dimension=expected_dimension)
        if resolved is None:
            return None, None, None
        dim, _label, factor, offset = resolved
        if expected_dimension is not None and dim != expected_dimension:
            return None, None, dim
        # 경도 등 교차변환 불가 차원은 값 그대로(정규 스케일 표기만 유지).
        if self.dimensions[dim].get("cross_scale_convertible") is False:
            return value, self.canonical_unit(dim), dim
        return value * factor + offset, self.canonical_unit(dim), dim


@lru_cache(maxsize=1)
def get_registry() -> UnitRegistry:
    return UnitRegistry()
