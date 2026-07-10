"""expand_records + check_records 결정적 파이프라인 (mapping 주어진 상태)."""

from engine.check_records import check_and_classify
from engine.expand_records import expand_document
from engine.match_registry import MaterialRegistry

# 물성이 열에 있는 전형적 표: 행=샘플, 열=인장강도/탄성률.
TABLE = {
    "table_id": "p5-t12",
    "doc_id": "demo",
    "page": 5,
    "caption": "Table 1. Mechanical properties.",
    "html_raw": (
        "<table><tbody>"
        "<tr><td>Sample</td><td>Tensile strength</td><td>Young's modulus</td></tr>"
        "<tr><td>PP</td><td>32.5</td><td>1.2</td></tr>"
        "<tr><td>PP + 20 wt% carbon fiber</td><td>68.1 ± 2.0</td><td>5.8</td></tr>"
        "</tbody></table>"),
    "grid": [
        ["Sample", "Tensile strength", "Young's modulus"],
        ["PP", "32.5", "1.2"],
        ["PP + 20 wt% carbon fiber", "68.1 ± 2.0", "5.8"],
    ],
    "mapping": {
        "table_id": "p5-t12",
        "orientation": "properties_in_columns",
        "header_row": 0,
        "label_col": 0,
        "columns": [
            {"index": 0, "role": "sample_label"},
            {"index": 1, "role": "property", "property": "tensile_strength", "unit": "MPa"},
            {"index": 2, "role": "property", "property": "tensile_modulus", "unit": "GPa"},
        ],
        "confidence": "high",
    },
}


# 회전(landscape) 표: 셀 텍스트가 문자 단위로 반전되는 경우가 있다(doxa 시절 회사 검증 A-5에서
# 관측 — 회전 페이지 텍스트 추출은 파서 무관의 실패 모드라 가드는 그대로 존치).
# "Reference"→"ecnerefeR", "[58]"→"]85[". 값 자체는 복구하지 않고 검수로 보낸다.
REVERSED_TABLE = {
    "table_id": "p9-t3",
    "doc_id": "demo",
    "page": 9,
    "caption": "Table 3. Literature comparison.",
    "html_raw": (
        "<table><tbody>"
        "<tr><td>elpmaS</td><td>Tensile strength</td><td>ecnerefeR</td></tr>"
        "<tr><td>PP</td><td>32.5</td><td>]85[</td></tr>"
        "</tbody></table>"),
    "grid": [
        ["elpmaS", "Tensile strength", "ecnerefeR"],
        ["PP", "32.5", "]85["],
    ],
    "mapping": {
        "table_id": "p9-t3",
        "orientation": "properties_in_columns",
        "header_row": 0,
        "label_col": 0,
        "columns": [
            {"index": 0, "role": "sample_label"},
            {"index": 1, "role": "property", "property": "tensile_strength", "unit": "MPa"},
            {"index": 2, "role": "other"},
        ],
        "confidence": "high",
    },
}


def test_reversed_table_flags_all_records_for_review():
    """A-5: 반전 트립와이어가 걸리면 그 표의 모든 레코드에 needs_image_review."""
    reg = MaterialRegistry()
    result = expand_document([REVERSED_TABLE], reg)
    assert result.records, "레코드가 하나도 안 나오면 트립와이어를 확인할 수 없다"
    for rec in result.records:
        assert "needs_image_review" in rec["flags"]


def test_reversed_table_values_untouched():
    """값은 고치지 않는다(불변식 4) — 플래그만 부여."""
    reg = MaterialRegistry()
    rec = expand_document([REVERSED_TABLE], reg).records[0]
    assert rec["value_raw"] == "32.5" and rec["value"] == 32.5


def test_normal_table_not_flagged():
    """정상 표에는 트립와이어가 걸리지 않는다(과탐지 억제)."""
    reg = MaterialRegistry()
    for rec in expand_document([TABLE], reg).records:
        assert "needs_image_review" not in rec["flags"]


IZOD_TABLE = {
    "table_id": "p2-t1",
    "doc_id": "demo",
    "page": 2,
    "caption": "Table 1. Izod impact strength.",
    "html_raw": ("<table><tbody>"
                 "<tr><td>Sample</td><td>Impact strength</td></tr>"
                 "<tr><td>PP</td><td>70.66</td></tr>"
                 "</tbody></table>"),
    "grid": [["Sample", "Impact strength"], ["PP", "70.66"]],
    "mapping": {
        "table_id": "p2-t1",
        "orientation": "properties_in_columns",
        "header_row": 0,
        "label_col": 0,
        "columns": [
            {"index": 0, "role": "sample_label"},
            {"index": 1, "role": "property", "property": "impact_strength", "unit": "J/m"},
        ],
        "confidence": "high",
    },
}


def test_izod_jm_yields_honest_missing_not_false_normalization():
    """B-1: 선형(J/m) 값을 면적 차원 물성에 넣으면 정규화하지 않고 결측 + 플래그."""
    reg = MaterialRegistry()
    rec = expand_document([IZOD_TABLE], reg).records[0]
    assert rec["value"] == 70.66 and rec["unit"] == "J/m"
    assert rec["value_normalized"] is None
    assert "unit_dimension_mismatch" in rec["flags"]


def test_expand_produces_records():
    reg = MaterialRegistry()
    result = expand_document([TABLE], reg)
    # 2 샘플 × 2 물성 = 4 레코드
    assert len(result.records) == 4
    ts = next(r for r in result.records
              if r["property"] == "tensile_strength" and r["sample"] == "PP")
    assert ts["value"] == 32.5
    assert ts["unit_normalized"] == "MPa"
    assert ts["source"] == {"doc": "demo", "page": 5, "table": "p5-t12", "row": 1, "col": 1}


def test_modulus_unit_normalized_to_gpa():
    reg = MaterialRegistry()
    result = expand_document([TABLE], reg)
    ym = next(r for r in result.records
              if r["property"] == "tensile_modulus" and r["sample"] == "PP")
    assert ym["value"] == 1.2 and ym["unit_normalized"] == "GPa"
    assert ym["value_normalized"] == 1.2


def test_filler_extracted():
    reg = MaterialRegistry()
    result = expand_document([TABLE], reg)
    cf = next(r for r in result.records if "carbon fiber" in r["sample"])
    assert cf["materials"] == ["pp"]
    assert any(f["material"] == "carbon-fiber" for f in cf["fillers"])
    assert cf.get("value_sd") == 2.0


def test_check_and_tier_auto():
    reg = MaterialRegistry()
    result = expand_document([TABLE], reg)
    summary = check_and_classify(result.records, [TABLE], reg)
    # 모든 재료 confirmed + high confidence + 검증 통과 → 전부 auto
    assert summary["auto_confirmed"] == 4
    assert summary["needs_human_review"] == 0
    assert all(r["status"] == "confirmed" and r["confirmed_by"] == "auto"
               for r in result.records)


def test_low_confidence_forces_human():
    reg = MaterialRegistry()
    table = {**TABLE, "mapping": {**TABLE["mapping"], "confidence": "low"}}
    result = expand_document([table], reg)
    summary = check_and_classify(result.records, [table], reg)
    assert summary["auto_confirmed"] == 0
    assert summary["needs_human_review"] == 4


def test_superscript_loss_recovered():
    # "1.2×104" → 12000 복구 + superscript_recovered 플래그(값 유지).
    reg = MaterialRegistry()
    table = {
        "table_id": "p1-t1", "doc_id": "d", "page": 1, "caption": None,
        "html_raw": "<table><tbody><tr><td>x</td><td>1.2×104</td></tr></tbody></table>",
        "grid": [["Sample", "Conductivity"], ["graphene", "1.2×104"]],
        "mapping": {
            "table_id": "p1-t1", "orientation": "properties_in_columns",
            "header_row": 0, "label_col": 0,
            "columns": [
                {"index": 0, "role": "sample_label"},
                {"index": 1, "role": "property",
                 "property": "electrical_conductivity", "unit": "S/m"},
            ],
            "confidence": "high"},
    }
    result = expand_document([table], reg)
    rec = result.records[0]
    assert rec["value"] == 12000.0
    assert "superscript_recovered" in rec["flags"]


def _one_cell_table(property_id, unit, value_raw, sample="graphene"):
    """단일 셀 표(properties_in_columns, high confidence) 픽스처."""
    html = f"<table><tbody><tr><td>x</td><td>{value_raw}</td></tr></tbody></table>"
    return {
        "table_id": "p1-t1", "doc_id": "d", "page": 1, "caption": None,
        "html_raw": html,
        "grid": [["Sample", property_id], [sample, value_raw]],
        "mapping": {
            "table_id": "p1-t1", "orientation": "properties_in_columns",
            "header_row": 0, "label_col": 0,
            "columns": [
                {"index": 0, "role": "sample_label"},
                {"index": 1, "role": "property", "property": property_id, "unit": unit},
            ],
            "confidence": "high"},
    }


def test_superscript_recovered_in_range_auto():
    # 복구값 12000 S/m 이 electrical_conductivity range(≤1e6) 안 → 자동확정 허용.
    reg = MaterialRegistry()
    table = _one_cell_table("electrical_conductivity", "S/m", "1.2×104")
    result = expand_document([table], reg)
    assert "superscript_recovered" in result.records[0]["flags"]
    summary = check_and_classify(result.records, [table], reg)
    assert summary["auto_confirmed"] == 1 and summary["needs_human_review"] == 0


def test_superscript_recovered_out_of_range_human():
    # 복구값 12000 W/m·K 이 thermal_conductivity range(≤100) 밖 → 사람 검수.
    reg = MaterialRegistry()
    table = _one_cell_table("thermal_conductivity", "W/m·K", "1.2×104")
    result = expand_document([table], reg)
    assert "superscript_recovered" in result.records[0]["flags"]
    summary = check_and_classify(result.records, [table], reg)
    assert summary["needs_human_review"] == 1 and summary["auto_confirmed"] == 0


def test_bare_number_candidate_human():
    # 마커 없는 "104" W/m·K: 복구/폐기 없이 value 보존 + superscript_loss_candidate → 검수.
    reg = MaterialRegistry()
    table = _one_cell_table("thermal_conductivity", "W/m·K", "104")
    result = expand_document([table], reg)
    rec = result.records[0]
    assert rec["value"] == 104.0
    assert "superscript_loss_candidate" in rec["flags"]
    summary = check_and_classify(result.records, [table], reg)
    assert summary["needs_human_review"] == 1 and summary["auto_confirmed"] == 0


def test_unit_header_row_not_expanded():
    # row0=물성명, row1=단위("g/cm3","m2/s") — 단위행은 전개하지 않고 단위 전파.
    reg = MaterialRegistry()
    html = ("<table><tbody>"
            "<tr><td>Sample</td><td>Density</td><td>Diffusivity</td></tr>"
            "<tr><td></td><td>g/cm3</td><td>m2/s</td></tr>"
            "<tr><td>graphene</td><td>1.8</td><td>0.0000012</td></tr>"
            "</tbody></table>")
    table = {
        "table_id": "p7-t3", "doc_id": "d", "page": 7, "caption": None,
        "html_raw": html,
        "grid": [["Sample", "Density", "Diffusivity"],
                 ["", "g/cm3", "m2/s"],
                 ["graphene", "1.8", "0.0000012"]],
        "mapping": {
            "table_id": "p7-t3", "orientation": "properties_in_columns",
            "header_row": 0, "label_col": 0,
            "columns": [
                {"index": 0, "role": "sample_label"},
                {"index": 1, "role": "property", "property": "density", "unit": None},
                {"index": 2, "role": "property", "property": "thermal_diffusivity",
                 "unit": None}],
            "confidence": "high"},
    }
    result = expand_document([table], reg)
    # 단위행(row1) 미전개 → 데이터행(row2)만 2 레코드.
    assert len(result.records) == 2
    # 허수값(g/cm3의 3, m2/s의 2) 레코드가 없어야 한다.
    assert all(r["value"] not in (3.0, 2.0) for r in result.records)
    dens = next(r for r in result.records if r["property"] == "density")
    assert dens["value"] == 1.8
    # 단위 헤더행에서 열 단위가 전파됨.
    assert dens["unit"] == "g/cm3" and dens["unit_normalized"] == "g/cm³"


def test_property_extra_forces_human():
    # 비핵심 자유문자열 물성은 검증 통과·high여도 검수 필수(§fix3).
    reg = MaterialRegistry()
    table = _one_cell_table("Iα(040)/Iα(110)", "dimensionless", "0.85")
    result = expand_document([table], reg)
    assert result.records[0]["property_extra"] is True
    summary = check_and_classify(result.records, [table], reg)
    assert summary["needs_human_review"] == 1 and summary["auto_confirmed"] == 0


# ── 리뷰논문 문헌 비교표: ref 열 기반 secondary 판정 (이슈 #1 C) ──────
# 타 논문 인용값을 primary로 두면 출처 오귀속이 된다(앵커를 따라가도 표에 그 숫자가 있어
# 결정적 검증에 안 걸린다). 반대 방향 오류는 --include-secondary로 복구되므로, 규칙은
# 보수적으로 기울되 자기 논문 행("This work")은 반드시 primary로 남긴다.
LITERATURE_TABLE = {
    "table_id": "p3-t2",
    "doc_id": "review",
    "page": 3,
    "caption": "Table 2. Thermal conductivity of polymer composites.",
    "html_raw": (
        "<table><tbody>"
        "<tr><td>Material</td><td>Thermal conductivity</td><td>Ref.</td></tr>"
        "<tr><td>PP + 10 wt% GNP</td><td>1.5</td><td>[58]</td></tr>"
        "<tr><td>epoxy + 30 wt% BN</td><td>2.1</td><td>Smith et al.</td></tr>"
        "<tr><td>PP + 20 wt% CF</td><td>3.0</td><td></td></tr>"
        "<tr><td>This work</td><td>3.2</td><td></td></tr>"
        "</tbody></table>"),
    "grid": [
        ["Material", "Thermal conductivity", "Ref."],
        ["PP + 10 wt% GNP", "1.5", "[58]"],
        ["epoxy + 30 wt% BN", "2.1", "Smith et al."],
        ["PP + 20 wt% CF", "3.0", ""],
        ["This work", "3.2", ""],
    ],
    "mapping": {
        "table_id": "p3-t2",
        "orientation": "properties_in_columns",
        "header_row": 0,
        "label_col": 0,
        "columns": [
            {"index": 0, "role": "sample_label"},
            {"index": 1, "role": "property", "property": "thermal_conductivity",
             "unit": "W/(m*K)"},
            {"index": 2, "role": "other"},
        ],
        "confidence": "high",
    },
}


def _by_sample(records):
    return {r["sample"]: r for r in records}


def test_ref_column_marks_cited_rows_secondary():
    recs = _by_sample(expand_document([LITERATURE_TABLE], MaterialRegistry()).records)
    for sample in ("PP + 10 wt% GNP", "epoxy + 30 wt% BN"):
        assert recs[sample]["secondary"] is True, sample
        assert "secondary_by_ref_column" in recs[sample]["flags"]


def test_this_work_row_stays_primary():
    recs = _by_sample(expand_document([LITERATURE_TABLE], MaterialRegistry()).records)
    this = recs["This work"]
    assert this["secondary"] is False
    assert "secondary_ambiguous" not in this["flags"]


def test_empty_ref_cell_is_primary_but_flagged_for_review():
    """빈 ref 셀은 값을 잃지 않도록 primary로 두되 자동확정을 막는다."""
    recs = _by_sample(expand_document([LITERATURE_TABLE], MaterialRegistry()).records)
    amb = recs["PP + 20 wt% CF"]
    assert amb["secondary"] is False
    assert "secondary_ambiguous" in amb["flags"]


def test_secondary_ambiguous_blocks_auto_confirm():
    """review_policy의 no_flags에 걸려 human 검수로 간다."""
    from engine.check_records import check_and_classify
    reg = MaterialRegistry()
    result = expand_document([LITERATURE_TABLE], reg)
    check_and_classify(result.records, [LITERATURE_TABLE], reg, set())
    amb = _by_sample(result.records)["PP + 20 wt% CF"]
    assert amb["review_tier"] == "human"


def test_ref_column_not_expanded_as_property():
    """ref 열 자체는 레코드를 만들지 않는다(role=other)."""
    recs = expand_document([LITERATURE_TABLE], MaterialRegistry()).records
    assert all(r["source"]["col"] == 1 for r in recs)


def test_normal_table_has_no_ref_flags():
    """ref 열이 없는 표는 이 규칙의 영향을 전혀 받지 않는다(과탐지 억제)."""
    for r in expand_document([TABLE], MaterialRegistry()).records:
        assert "secondary_by_ref_column" not in r["flags"]
        assert "secondary_ambiguous" not in r["flags"]
        assert r["secondary"] is False


def test_llm_secondary_rows_still_honored():
    """결정적 규칙과 LLM secondary_rows는 합집합 — 어느 쪽이 잡아도 secondary."""
    import copy
    t = copy.deepcopy(LITERATURE_TABLE)
    t["mapping"]["secondary_rows"] = [4]        # LLM이 This work 행을 secondary로 봤다면
    recs = _by_sample(expand_document([t], MaterialRegistry()).records)
    assert recs["This work"]["secondary"] is True
