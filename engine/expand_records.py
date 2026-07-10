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
# 리뷰논문의 문헌 비교표는 "Ref." 열로 타 논문 값을 인용한다. 이 값을 1차 측정값으로
# 두면 출처 오귀속이 된다 — 앵커를 따라가도 표에 그 숫자가 있어 결정적 검증에 걸리지 않는다.
# 반대 방향 오류(1차값을 secondary로)는 --include-secondary로 복구되므로 보수적으로 본다.
_REF_HEADER_RE = re.compile(r"^\s*(refs?\.?|references?|ref\.?\s*no\.?)\s*$", re.IGNORECASE)
# 자기 논문 행: 비교표에서 ref를 비워두거나 "This work"로 적는다 — 반드시 primary로 남긴다.
_THIS_WORK_RE = re.compile(
    r"\b(this|present|current|our)\s+(work|study|paper|research)\b|본\s*연구|현\s*연구",
    re.IGNORECASE)
# ref 셀의 인용 표기: [58] · [12,13] · [12-15] · 58 · Smith et al. · Kim (2019)
# 맨숫자도 인용으로 본다 — ref 열의 숫자는 측정값일 수 없다.
_CITATION_RE = re.compile(
    r"^\s*(?:refs?\.?\s*)?(?:"
    r"\[\s*\d+(?:\s*[-–,]\s*\d+)*\s*\]"
    r"|\d{1,3}"
    r"|[A-Z][\w\-']+\s+(?:et\s+al\.?|and\s+[A-Z][\w\-']+)(?:\s*[\(\[]?\d{4}[\)\]]?)?"
    r"|[A-Z][\w\-']+\s*[\(\[]\d{4}[\)\]]"
    r")\s*[.,]?\s*$")

# 회전(landscape) 표에서 셀 텍스트가 문자 단위로 반전되는 오염이 PDF 파서 산출물에서
# 관찰된다("[58]"→"]85["). bbox에 회전 플래그가 없어 json만으론 감지할 수 없고, <br/>가
# 섞인 셀은 단순 역순 복구도 맞지 않는다. 그래서 값을 고치지 않고 검수로 보낸다.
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


def _find_ref_column(grid: list[list[str]], header_row: int,
                     columns: dict) -> int | None:
    """헤더행에서 'Ref.'류 열의 인덱스를 찾는다. 없으면 None(규칙 미적용).

    property 역할이 배정된 열은 후보에서 뺀다 — 물성 열을 ref로 오인하면 안 된다.
    """
    if header_row >= len(grid):
        return None
    for i, cell in enumerate(grid[header_row]):
        if columns.get(i, {}).get("role") == "property":
            continue
        if _REF_HEADER_RE.match(cell or ""):
            return i
    return None


def _ref_verdict(row: list[str], ref_col: int, sample: str) -> str:
    """행 하나의 출처 판정: 'secondary' | 'primary' | 'ambiguous'."""
    cell = (row[ref_col] if ref_col < len(row) else "").strip()
    if _THIS_WORK_RE.search(cell) or _THIS_WORK_RE.search(sample or ""):
        return "primary"
    if not cell:
        # 자기 논문 행이 ref를 비워두는 관행이 있어 값을 버리지 않는다. 다만 자동확정은 막는다.
        return "ambiguous"
    if _CITATION_RE.match(cell):
        return "secondary"
    return "ambiguous"   # 읽을 수 없는 ref 표기 — 지어내지 말고 검수로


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
                 unmatched_acc: list[str],
                 extra_flags: list[str] | None = None) -> dict | None:
    """셀 하나 → 레코드. 결측/비수치는 None 반환(레코드 만들지 않음)."""
    property_id = resolve_property_id(property_name) if property_name else None
    # property·unit을 넘겨 범위 기반 위첨자 소실(superscript_loss_candidate) 판정 활성화.
    pv = parse_value(value_raw, property_id=property_id, unit=unit_str)
    if not pv.parse_ok:
        return None
    materials, fillers, unmatched = extract_composition(sample, registry)
    for u in unmatched:
        if u not in unmatched_acc:
            unmatched_acc.append(u)
    row_flags: list[str] = list(extra_flags or [])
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
        # 문헌 비교표의 "Ref." 열. 없으면 규칙 미적용(모든 행 primary — 기존 동작).
        ref_col = _find_ref_column(grid, header_row, columns)
        for r_idx, row in enumerate(grid):
            if r_idx == header_row or r_idx in unit_rows:
                continue
            sample = row[label_col] if label_col < len(row) else ""
            verdict = _ref_verdict(row, ref_col, sample) if ref_col is not None else None
            # LLM의 secondary_rows와 결정적 판정은 합집합 — 어느 쪽이 잡아도 secondary.
            is_secondary = r_idx in secondary_rows or verdict == "secondary"
            ref_flags = {"secondary": ["secondary_by_ref_column"],
                         "ambiguous": ["secondary_ambiguous"]}.get(verdict, [])
            for c_idx, cell in enumerate(row):
                col = columns.get(c_idx)
                if not col or col["role"] != "property":
                    continue
                unit = col.get("unit") or col_units.get(c_idx)
                rec = _make_record(
                    doc_id, table_id, page, r_idx, c_idx, sample, cell,
                    col.get("property"), unit, col.get("condition"),
                    is_secondary, registry, unmatched_acc, extra_flags=ref_flags)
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
