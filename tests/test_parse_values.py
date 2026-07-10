"""engine/parse_values.py — 수치 분해·단위변환·오염 탐지 (브리프 규격)."""

from engine.parse_values import check_range, convert, parse_value


# ── 단일/구분자 ────────────────────────────────────────────────────────
def test_plain_number():
    pv = parse_value("0.42")
    assert pv.value == 0.42 and pv.parse_ok and not pv.flags


def test_thousands_comma():
    pv = parse_value("1,250")
    assert pv.value == 1250.0 and pv.parse_ok


# ── 불확도 ─────────────────────────────────────────────────────────────
def test_mean_sd():
    pv = parse_value("35 ± 3")
    assert pv.value == 35.0 and pv.value_sd == 3.0 and pv.parse_ok


def test_mean_sd_no_space():
    pv = parse_value("19.2±1.1")
    assert pv.value == 19.2 and pv.value_sd == 1.1


# ── 범위 (뭉개지 않음) ─────────────────────────────────────────────────
def test_range_dash():
    pv = parse_value("0.2–0.5")
    assert pv.value is None and pv.value_min == 0.2 and pv.value_max == 0.5


def test_range_hyphen():
    pv = parse_value("0.2-0.5")
    assert pv.value_min == 0.2 and pv.value_max == 0.5


def test_range_to():
    pv = parse_value("10 to 20")
    assert pv.value_min == 10.0 and pv.value_max == 20.0


# ── 부등호·근사 ────────────────────────────────────────────────────────
def test_less_than():
    pv = parse_value("<0.1")
    assert pv.value_qualifier == "<" and pv.value == 0.1


def test_greater_than():
    pv = parse_value(">99.9")
    assert pv.value_qualifier == ">" and pv.value == 99.9


def test_approx_tilde():
    pv = parse_value("~15")
    assert pv.value_qualifier == "~" and pv.value == 15.0


def test_approx_symbol():
    pv = parse_value("≈15")
    assert pv.value_qualifier == "~" and pv.value == 15.0


# ── 지수 표기 ──────────────────────────────────────────────────────────
def test_exponent_superscript():
    pv = parse_value("1.2×10⁴")
    assert pv.value == 12000.0 and "superscript_recovered" not in pv.flags


def test_exponent_caret():
    pv = parse_value("1.2×10^4")
    assert pv.value == 12000.0


def test_exponent_E():
    pv = parse_value("1.2E4")
    assert pv.value == 12000.0


def test_exponent_negative_caret():
    pv = parse_value("10^-5")
    assert pv.value == 1e-5


def test_superscript_recovered():
    # 위첨자 소실: ×10 뒤 평문 지수 → 1.2e4 복구 + flag.
    pv = parse_value("1.2×104")
    assert pv.value == 12000.0
    assert "superscript_recovered" in pv.flags


def test_uppercase_x_multiplication_recovered():
    """실제 논문은 곱셈기호로 대문자 X를 흔히 쓴다(회사 검증 A-4).

    소문자만 허용하던 정규식은 지수를 플래그 없이 조용히 소실시켰다(value=6.8).
    """
    pv = parse_value("6.8 X 105")
    assert pv.value == 680000.0
    assert "superscript_recovered" in pv.flags


def test_uppercase_x_with_unicode_superscript():
    """대문자 X + 유니코드 위첨자가 살아있으면 가수를 잃지 않는다(복구 플래그 없음)."""
    pv = parse_value("6.8 X 10⁵ S/m")
    assert pv.value == 680000.0
    assert "superscript_recovered" not in pv.flags


def test_lowercase_x_multiplication_still_works():
    pv = parse_value("1.2 x 104")
    assert pv.value == 12000.0
    assert "superscript_recovered" in pv.flags


# ── 백분율·괄호 ────────────────────────────────────────────────────────
def test_percent_attached():
    pv = parse_value("45%")
    assert pv.value == 45.0 and pv.unit_in_cell == "%"


def test_parenthetical_main_value_only():
    pv = parse_value("62 (9.0)")
    assert pv.value == 62.0 and "parenthetical_value" in pv.flags


# ── 경계/텍스트 ────────────────────────────────────────────────────────
def test_nullish():
    for s in ["", "-", "N/A", "n.d.", "—"]:
        assert not parse_value(s).parse_ok


def test_text_cell_not_parseable():
    pv = parse_value("see text")
    assert not pv.parse_ok and pv.value is None


# ── 오염 후보 (range 기반) ─────────────────────────────────────────────
def test_superscript_loss_candidate_bare_10_out_of_range():
    # thermal_conductivity range_hint 상한 100 → "104"는 밖 → 후보 플래그.
    pv = parse_value("104", property_id="thermal_conductivity", unit="W/m·K")
    assert pv.value == 104.0
    assert "superscript_loss_candidate" in pv.flags


def test_no_candidate_when_in_range():
    # tensile_strength range 상한 8000 → "104 MPa"는 정상 → 플래그 없음.
    pv = parse_value("104", property_id="tensile_strength", unit="MPa")
    assert "superscript_loss_candidate" not in pv.flags


def test_no_candidate_without_property():
    # property 미지정이면 range 판정 불가 → 플래그 없음(과탐지 억제).
    pv = parse_value("104")
    assert not pv.flags


# ── 단위 변환 헬퍼 ─────────────────────────────────────────────────────
def test_convert_gpa_to_mpa():
    v, u = convert(1.0, "GPa", "modulus")
    assert v == 1.0 and u == "GPa"
    v2, u2 = convert(1.0, "MPa", "modulus")
    assert v2 == 0.001 and u2 == "GPa"


def test_convert_stress_gpa_to_mpa():
    v, u = convert(1.0, "GPa", "stress")
    assert v == 1000.0 and u == "MPa"


def test_convert_fahrenheit_to_celsius():
    v, u = convert(212.0, "°F", "temperature")
    assert abs(v - 100.0) < 1e-6 and u == "°C"


def test_convert_sm_to_canonical():
    # S/cm → S/m (canonical).
    v, u = convert(1.0, "S/cm", "conductivity")
    assert v == 100.0 and u == "S/m"


def test_convert_unknown_unit():
    assert convert(5.0, "furlongs", "stress") == (None, None)


def test_check_range():
    assert check_range(0.42, "thermal_conductivity") is True
    assert check_range(500.0, "thermal_conductivity") is False
    assert check_range(None, "thermal_conductivity") is None


# ── 단위 표기 셀 가드 (단위 헤더행 오추출 방지) ────────────────────────
def test_unit_like_cells_not_parsed():
    # "g/cm3"의 3, "m2/s"의 2를 값으로 뽑지 않는다.
    for c in ["g/cm3", "m2/s", "J/gK", "g/cm³", "MPa", "W/m·K"]:
        pv = parse_value(c)
        assert pv.parse_ok is False, c
        assert "unit_like_cell" in pv.flags, c
        assert pv.value is None, c


def test_value_cells_not_flagged_unit():
    # 실제 값 셀은 단위 가드에 걸리지 않는다.
    for c in ["104", "0.42", "20 GPa", "45%", "1.2×104", "35 ± 3"]:
        pv = parse_value(c)
        assert pv.parse_ok is True, c
        assert "unit_like_cell" not in pv.flags, c
