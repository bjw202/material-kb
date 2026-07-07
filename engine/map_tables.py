"""[LLM ①] 문서 전 표의 컬럼 의미를 한 번의 번들 호출로 매핑 (ARCHITECTURE §2c).

입력은 표마다 caption + 헤더행 + 표본행 2~3개(전체 grid 아님) — 토큰 절약.
출력(JSON, 스키마 검증)은 표별 방향·컬럼 역할·단위·조건·secondary/footnote 행과
confidence. 검증 실패 표만 게이트웨이가 재시도. 결과를 tables/*.json에 병합한다.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.llm_gateway import LLMGateway

# 매핑 출력 스키마 (gateway가 jsonschema 검증).
MAPPING_SCHEMA = {
    "type": "object",
    "properties": {
        "tables": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "table_id": {"type": "string"},
                    "orientation": {
                        "enum": ["properties_in_columns", "properties_in_rows",
                                 "composition_matrix", "other"]
                    },
                    "header_row": {"type": "integer"},
                    "label_col": {"type": "integer"},
                    "columns": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "index": {"type": "integer"},
                                "role": {"enum": ["sample_label", "property", "unit",
                                                  "condition", "composition", "ignore"]},
                                "property": {"type": ["string", "null"]},
                                "unit": {"type": ["string", "null"]},
                                "condition": {"type": ["string", "null"]},
                                "filler_material": {"type": ["string", "null"]},
                            },
                            "required": ["index", "role"],
                            "additionalProperties": False,
                        },
                    },
                    "rows": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "index": {"type": "integer"},
                                "property": {"type": ["string", "null"]},
                                "unit": {"type": ["string", "null"]},
                                "condition": {"type": ["string", "null"]},
                            },
                            "required": ["index"],
                            "additionalProperties": False,
                        },
                    },
                    "secondary_rows": {"type": "array", "items": {"type": "integer"}},
                    "footnote_rows": {"type": "array", "items": {"type": "integer"}},
                    "confidence": {"enum": ["high", "medium", "low"]},
                    "flags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["table_id", "orientation", "columns", "confidence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["tables"],
    "additionalProperties": False,
}


def _table_digest(table: dict, sample_rows: int = 3) -> dict:
    """표 하나를 압축: caption + 헤더행 + 표본행 2~3개 + 전체 행 라벨.

    all_row_labels(각 행 첫 열 전체)를 항상 포함 — 행지향 표에서 mapping이 모든 행에
    property를 완결 배정하도록. 라벨은 짧아 토큰 부담이 작다. 데이터 표본은 2~3행 유지.
    """
    grid = table.get("grid", [])
    header = grid[0] if grid else []
    samples = grid[1:1 + sample_rows]
    all_row_labels = [(row[0] if row else "") for row in grid]
    return {
        "table_id": table["table_id"],
        "caption": table.get("caption"),
        "n_rows": table.get("n_rows"),
        "n_cols": table.get("n_cols"),
        "header_row": header,
        "sample_rows": samples,
        "all_row_labels": all_row_labels,
    }


def build_prompt(digests: list[dict], property_ids: list[str]) -> str:
    return (
        "아래는 한 논문의 모든 표다. 각 표의 컬럼(또는 행) 의미를 매핑하라.\n\n"
        "판단 기준:\n"
        "- orientation: 물성이 열에 있으면 properties_in_columns(행=샘플), 물성이 "
        "행에 있으면 properties_in_rows(열=샘플), 조성표(행=샘플, 열=성분 wt%/vol%)는 "
        "composition_matrix, 그 외 other.\n"
        "- 각 컬럼 role: sample_label(행 라벨), property(물성값 열), unit(단위 전용 열), "
        "condition(측정조건 열), composition(필러 함량 열), ignore.\n"
        "- role=property면 property에 아래 표준 물성 id 중 가장 맞는 것을 쓰되, 없으면 "
        "자유 문자열. unit에는 그 열의 단위, condition에는 방향/온도/규격.\n"
        "- role=composition이면 filler_material에 그 열이 나타내는 재료명(예: 'CF','GNP').\n"
        "- properties_in_rows면 rows[]에 각 물성 행의 index/property/unit/condition을 채워라. "
        "sample_rows는 2~3행 표본뿐이지만 all_row_labels에 **모든 행 라벨**이 있으니, "
        "그 전체 목록을 보고 데이터 행 전부(표본에 없는 행 포함)에 대해 rows[]를 완결하라 "
        "— 표본 개수에 그치지 마라.\n"
        "- 물성명 행 아래에 단위만 있는 행(예: '-','J/gK','g/cm3','m2/s')은 데이터가 아니라 "
        "단위 헤더행이다. 그 단위를 해당 열/행의 unit으로 반영하고 데이터 행으로 취급하지 마라.\n"
        "- secondary_rows: 표 안 문헌 인용 비교값 행. footnote_rows: 각주 표식이 걸린 행.\n"
        "- confidence: 헤더가 명확하면 high, 모호하면 medium/low.\n\n"
        f"표준 물성 id: {', '.join(property_ids)}\n\n"
        f"표들(JSON):\n{json.dumps(digests, ensure_ascii=False)}"
    )


def map_tables(doc_dir: Path, gateway: LLMGateway, property_ids: list[str],
               *, model: str = "sonnet") -> dict:
    """tables/*.json 전체를 번들 매핑하고 각 파일에 mapping을 병합한다.

    반환: {table_id: mapping} 및 게이트웨이 계량은 gateway가 기록.
    표가 없으면 LLM 호출 0회.
    """
    doc_dir = Path(doc_dir)
    doc_id = doc_dir.name
    table_paths = sorted((doc_dir / "tables").glob("*.json"))
    if not table_paths:
        return {}

    tables = [json.loads(p.read_text(encoding="utf-8")) for p in table_paths]
    digests = [_table_digest(t) for t in tables]
    prompt = build_prompt(digests, property_ids)

    result = gateway.call("map_tables", prompt, MAPPING_SCHEMA,
                          doc_id=doc_id, model=model)

    mapping_by_id = {m["table_id"]: m for m in result.get("tables", [])}
    for path, table in zip(table_paths, tables):
        table["mapping"] = mapping_by_id.get(table["table_id"])
        path.write_text(json.dumps(table, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    return mapping_by_id
