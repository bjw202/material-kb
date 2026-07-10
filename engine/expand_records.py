"""[결정적] 매핑+grid → long-format 레코드 (ARCHITECTURE §2 stage d, §4).

셀 1개 = 레코드 1개. value_raw는 원문 불변, 수치분해는 parse_values, 단위변환은
units.py 계수, 조건·단위 전파, 앵커 {doc,page,table,row,col} 부여. 재료명은
match_registry로 canonical 자동 매칭하고 미매칭 이름은 수집(normalize_materials용).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.domain_config import load_properties, resolve_property_id
from engine.match_registry import MaterialRegistry
from engine.parse_values import parse_value
from engine.units import get_registry as get_unit_registry

# 함량 표기: "30 wt%", "5 vol%", "1wt.%"
_FRACTION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(wt|vol)\.?\s*%", re.IGNORECASE)
# 샘플 라벨 토큰 분리자
_LABEL_SPLIT_RE = re.compile(r"[/+,、]| and ", re.IGNORECASE)
# 등급/그레이드 코드(재료 아님): 대문자+숫자 (M5, C20)
_GRADE_CODE_RE = re.compile(r"^[A-Za-z]{1,3}\d{1,3}$")
# 회전(landscape) 표에서 doxa가 셀 텍스트를 문자 단위로 반전시키는 오염이 있다
# ("[58]"→"]85["). bbox에 회전 플래그가 없어 json만으론 감지할 수 없고, <br/>가 섞인
# 셀은 단순 역순 복구도 맞지 않는다. 그래서 값을 고치지 않고 검수로 보낸다.
# 닫는 대괄호가 여는 대괄호보다 먼저 오는 패턴은 정상 표 텍스트에 나오지 않는다.
_REVERSED_BRACKET_RE = re.compile(r"\]\s*\d+\s*\[")


def _detect_unit_rows(grid: list[list[str]], columns: dict,
                      header_row: int) -> tuple[set[int], dict[int, str]]:
    """단위 헤더행 탐지 (properties_in_columns). 반환: (단위행 인덱스, 열→단위).

    property/composition 열의 데이터 셀 과반이 단위 표기면 그 행을 단위행으로 보고,
    그 셀들을 해당 열의 단위로 전파(열머리 단위가 mapping에 없을 때 보조).
    """
    ureg = get_unit_registry()
    data_cols = [i for i, c in columns.items()
                 if c.get("role") in ("property", "composition")]
    unit_rows: set[int] = set()
    col_units: dict[int, str] = {}
    for r_idx, row in enumerate(grid):
        if r_idx == header_row:
            continue
        cells = [(i, row[i]) for i in data_cols if i < len(row) and row[i].strip()]
        if len(cells) < 2:
            continue
        unit_like = [(i, v) for i, v in cells if ureg.looks_like_unit(v)]
        if len(unit_like) >= max(2, (len(cells) + 1) // 2):  # 과반
            unit_rows.add(r_idx)
            for i, v in unit_like:
                col_units.setdefault(i, v)
    return unit_rows, col_units


@dataclass
class ExpandResult:
    records: list[dict] = field(default_factory=list)
    unmatched_materials: list[str] = field(default_factory=list)


def extract_composition(label: str, registry: MaterialRegistry
                        ) -> tuple[list[str], list[dict], list[str]]:
    """샘플 라벨 → (matrix materials, fillers[{material,fraction}], 미매칭 이름).

    함량(wt%/vol%)이 붙은 토큰은 filler, 아니면 matrix material로 본다.
    """
    materials: list[str] = []
    fillers: list[dict] = []
    unmatched: list[str] = []
    if not label:
        return materials, fillers, unmatched

    for token in _LABEL_SPLIT_RE.split(label):
        token = token.strip()
        if not token:
            continue
        frac_m = _FRACTION_RE.search(token)
        fraction = frac_m.group(0) if frac_m else None
        name = _FRACTION_RE.sub("", token).strip(" -.")
        if not name or name.isdigit():
            continue
        mid = registry.match_id(name)
        if mid:
            if fraction:
                fillers.append({"material": mid, "fraction": fraction})
            elif mid not in materials:
                materials.append(mid)
        else:
            if _GRADE_CODE_RE.match(name):
                continue  # 그레이드 코드는 재료 매칭 대상 아님
            if re.search(r"[A-Za-z]", name) and len(name) <= 40:
                unmatched.append(name)
    return materials, fillers, unmatched


def _normalize_value_fields(rec: dict, property_id: str | None, unit_str: str | None):
    """단위 정규화 필드 채우기. property의 dimension 기준으로 변환."""
    props = load_properties()
    ureg = get_unit_registry()
    rec["unit"] = unit_str
    rec["unit_normalized"] = None
    rec["value_normalized"] = None
    if not unit_str:
        return
    dim = props.get(property_id, {}).get("dimension") if property_id else None
    base = rec.get("value")
    if base is None:
        # 범위만 있으면 대표값 대신 min을 변환 참고용으로 두지 않는다(뭉갬 방지).
        resolved = ureg.resolve(unit_str, dimension=dim)
        if resolved:
            rec["unit_normalized"] = ureg.canonical_unit(resolved[0])
        return
    val_norm, canon_unit, got_dim = ureg.normalize_value(
        base, unit_str, expected_dimension=dim)
    if canon_unit is not None:
        rec["unit_normalized"] = canon_unit
        rec["value_normalized"] = val_norm
    elif got_dim is not None and dim is not None and got_dim != dim:
        rec.setdefault("flags", []).append("unit_dimension_mismatch")


def _range_hint_flag(rec: dict, property_id: str | None) -> None:
    """value_normalized가 물성 range_hint를 crass하게 벗어나면 오염 후보 플래그."""
    if property_id is None:
        return
    hint = load_properties().get(property_id, {}).get("value_range_hint")
    v = rec.get("value_normalized")
    if not hint or v is None:
        return
    lo, hi = hint
    # 상한의 100배 초과 등 자릿수 이탈만 잡는다(정상 산포 오탐 방지).
    if v > hi * 100 or (v > 0 and v < lo / 100):
        rec.setdefault("flags", []).append("range_hint_outlier")


def _make_record(doc_id: str, table_id: str, page: int, row: int, col: int,
                 sample: str, value_raw: str, property_name: str | None,
                 unit_str: str | None, condition: str | None,
                 secondary: bool, registry: MaterialRegistry,
                 unmatched_acc: list[str]) -> dict | None:
    """셀 하나 → 레코드. 결측/비수치는 None 반환(레코드 만들지 않음)."""
    property_id = resolve_property_id(property_name) if property_name else None
    # property·unit을 넘겨 범위 기반 위첨자 소실(doxa_corrupted_candidate) 판정 활성화.
    pv = parse_value(value_raw, property_id=property_id, unit=unit_str)
    if not pv.parse_ok:
        return None
    materials, fillers, unmatched = extract_composition(sample, registry)
    for u in unmatched:
        if u not in unmatched_acc:
            unmatched_acc.append(u)
    row_flags: list[str] = []
    if unmatched:
        # 샘플에 미매칭 재료가 섞이면 자동확정 불가(§6 new_canonical_id).
        row_flags.append("new_material_candidate")

    rec: dict = {
        "id": f"r-{table_id}-r{row}-c{col}",
        "sample": sample,
        "materials": materials,
        "fillers": fillers,
        "property": property_id or (property_name or "unknown"),
        "property_extra": property_id is None,
        "value_raw": value_raw,
        "value": pv.value,
        "value_min": pv.value_min,
        "value_max": pv.value_max,
        "value_sd": pv.value_sd,
        "value_qualifier": pv.value_qualifier,
        "conditions": condition,
        "secondary": secondary,
        "source": {"doc": doc_id, "page": page, "table": table_id,
                   "row": row, "col": col},
        "status": "draft",
        "confirmed_by": None,
        "flags": list(pv.flags) + row_flags,
    }
    unit_str = unit_str or pv.unit_in_cell
    _normalize_value_fields(rec, property_id, unit_str)
    _range_hint_flag(rec, property_id)
    return rec


def expand_table(table: dict, registry: MaterialRegistry,
                 unmatched_acc: list[str]) -> list[dict]:
    """표 하나(mapping 포함) → 레코드 리스트."""
    mapping = table.get("mapping")
    grid = table.get("grid", [])
    if not mapping or not grid:
        return []

    doc_id = table["doc_id"]
    table_id = table["table_id"]
    page = table["page"]
    orientation = mapping.get("orientation", "other")
    header_row = mapping.get("header_row", 0)
    label_col = mapping.get("label_col", 0)
    secondary_rows = set(mapping.get("secondary_rows", []))
    columns = {c["index"]: c for c in mapping.get("columns", [])}

    records: list[dict] = []

    if orientation == "properties_in_columns":
        # 단위 헤더행 탐지: 데이터 셀 과반이 단위 표기면 그 행은 전개하지 않고
        # 단위를 열로 전파(열머리 단위가 비어 있을 때). "g/cm3" 허수 레코드 방지.
        unit_rows, col_units = _detect_unit_rows(grid, columns, header_row)
        for r_idx, row in enumerate(grid):
            if r_idx == header_row or r_idx in unit_rows:
                continue
            sample = row[label_col] if label_col < len(row) else ""
            for c_idx, cell in enumerate(row):
                col = columns.get(c_idx)
                if not col or col["role"] != "property":
                    continue
                unit = col.get("unit") or col_units.get(c_idx)
                rec = _make_record(
                    doc_id, table_id, page, r_idx, c_idx, sample, cell,
                    col.get("property"), unit, col.get("condition"),
                    r_idx in secondary_rows, registry, unmatched_acc)
                if rec:
                    records.append(rec)

    elif orientation == "properties_in_rows":
        rows_meta = {r["index"]: r for r in mapping.get("rows", [])}
        header = grid[header_row] if header_row < len(grid) else []
        for r_idx, row in enumerate(grid):
            rmeta = rows_meta.get(r_idx)
            if not rmeta or r_idx == header_row:
                continue
            for c_idx, cell in enumerate(row):
                if c_idx == label_col:
                    continue
                sample = header[c_idx] if c_idx < len(header) else ""
                rec = _make_record(
                    doc_id, table_id, page, r_idx, c_idx, sample, cell,
                    rmeta.get("property"), rmeta.get("unit"), rmeta.get("condition"),
                    r_idx in secondary_rows, registry, unmatched_acc)
                if rec:
                    records.append(rec)

    # composition_matrix / other: 물성 레코드 생성 대상 아님(조성은 필러 참조용).
    if records and _looks_reversed(grid):
        for rec in records:
            rec.setdefault("flags", []).append("needs_image_review")
    return records


def _looks_reversed(grid: list[list[str]]) -> bool:
    """회전 표의 문자 반전 오염 트립와이어. 셀 하나라도 걸리면 표 전체가 의심스럽다."""
    return any(_REVERSED_BRACKET_RE.search(cell)
               for row in grid for cell in row if cell)


def expand_document(tables: list[dict], registry: MaterialRegistry) -> ExpandResult:
    """문서 전 표 → 레코드 + 미매칭 재료 수집."""
    result = ExpandResult()
    for table in tables:
        result.records.extend(expand_table(table, registry, result.unmatched_materials))
    return result
