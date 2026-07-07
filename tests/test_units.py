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
