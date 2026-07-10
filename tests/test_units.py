"""engine/units.py — 단위 파싱·변환."""

import pytest

from engine.units import get_registry


def test_conductivity_scm_to_sm():
    ureg = get_registry()
    v, unit, dim = ureg.normalize_value(1.0, "S/cm")
    assert v == 100.0 and unit == "S/m" and dim == "conductivity"


def test_stress_gpa_to_mpa():
    ureg = get_registry()
    v, unit, _ = ureg.normalize_value(1.0, "GPa", expected_dimension="stress")
    assert v == 1000.0 and unit == "MPa"


def test_temperature_kelvin_offset():
    ureg = get_registry()
    v, unit, _ = ureg.normalize_value(300.0, "K")
    assert unit == "°C" and abs(v - 26.85) < 1e-6


def test_unit_alias_variants():
    ureg = get_registry()
    for variant in ["W/mK", "W m-1 K-1", "W/(m·K)"]:
        resolved = ureg.resolve(variant)
        assert resolved and resolved[0] == "thermal_conductivity"


def test_dimension_mismatch_returns_none():
    ureg = get_registry()
    # MPa를 thermal_conductivity로 변환 요청 → 변환 안 함.
    v, unit, dim = ureg.normalize_value(5.0, "MPa", expected_dimension="thermal_conductivity")
    assert v is None and unit is None and dim == "stress"


def test_hardness_no_cross_scale():
    ureg = get_registry()
    v, unit, _ = ureg.normalize_value(80.0, "Shore A")
    # 교차변환 금지: 값 그대로.
    assert v == 80.0


def test_unknown_unit():
    ureg = get_registry()
    assert ureg.resolve("furlongs") is None


# ── 충격에너지: 선형(J/m) vs 면적(kJ/m²) 차원 분리 (회사 검증 B-1) ──────
def test_impact_linear_and_area_are_distinct_dimensions():
    ureg = get_registry()
    assert ureg.resolve("J/m")[0] == "impact_energy_linear"
    assert ureg.resolve("kJ/m²")[0] == "impact_energy_area"


def test_izod_jm_not_falsely_relabeled_as_kjm2():
    """70.66 J/m을 면적 차원으로 요청하면 변환하지 않는다(라벨만 바뀌는 거짓 정규화 방지)."""
    ureg = get_registry()
    v, unit, dim = ureg.normalize_value(
        70.66, "J/m", expected_dimension="impact_energy_area")
    assert v is None and unit is None
    assert dim == "impact_energy_linear"


def test_ft_lb_per_inch_converts_to_jm():
    ureg = get_registry()
    v, unit, _ = ureg.normalize_value(1.0, "ft·lb/in")
    assert unit == "J/m" and abs(v - 53.3787) < 1e-4
