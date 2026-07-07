"""config/ 도메인 데이터 로더 (properties/units/materials/review_policy).

엔진 여러 모듈이 공유. 캐시해 파일 I/O를 줄인다.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"


@lru_cache(maxsize=1)
def load_properties() -> dict:
    """id → {name_ko, aliases, default_unit, dimension, value_range_hint}."""
    data = yaml.safe_load((CONFIG_DIR / "properties.yaml").read_text(encoding="utf-8"))
    return {p["id"]: p for p in data["properties"]}


@lru_cache(maxsize=1)
def property_ids() -> tuple[str, ...]:
    return tuple(load_properties().keys())


@lru_cache(maxsize=1)
def load_review_policy() -> dict:
    return yaml.safe_load((CONFIG_DIR / "review_policy.yaml").read_text(encoding="utf-8"))


def resolve_property_id(name: str) -> str | None:
    """물성 이름/별칭 → canonical id (casefold 매칭). 미등록은 None."""
    if not name:
        return None
    key = name.strip().casefold()
    for pid, spec in load_properties().items():
        if key == pid.casefold() or key == spec["name_ko"].casefold():
            return pid
        for alias in spec.get("aliases", []):
            if key == alias.casefold():
                return pid
    return None
