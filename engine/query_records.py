"""[결정적] 물성 레코드 수치·범주 필터 CLI (ARCHITECTURE §5).

LLM 눈대중 금지 — 수치 질의는 코드 필터가 답한다. 모든 출력행에 앵커(doc,page,table,
row,col)와 value_raw를 실어, 질의 스킬이 그대로 인용(§5 답변 규칙: 수치 주장엔 앵커)한다.
인덱스(kb/index/records.duckdb)가 없으면 자동 빌드한다.

예: uv run python -m engine.query_records --property thermal_conductivity --max 1 \
        --unit-normalized --status confirmed --format table
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from engine.build_index import REPO_ROOT, build_index, index_path
from engine.domain_config import resolve_property_id

# 출력에 싣는 컬럼(앵커·value_raw 필수).
_OUT_COLS = [
    "doc_id", "page", "table_anchor", "row", "col", "sample", "property",
    "materials", "fillers", "value_raw", "value", "value_normalized",
    "unit", "unit_normalized", "value_qualifier", "conditions", "secondary",
    "status", "confirmed_by", "flags", "record_id",
]


def _ensure_index(repo_root: Path) -> Path:
    db = index_path(repo_root)
    if not db.exists():
        build_index(repo_root)
    return db


def run_query(repo_root: Path = REPO_ROOT, *, property: str | None = None,
              include_extra: bool = False, min_value: float | None = None,
              max_value: float | None = None, unit_normalized: bool = False,
              material: str | None = None, filler: str | None = None,
              doc_id: str | None = None, status: str | None = None,
              include_secondary: bool = False,
              limit: int | None = None) -> list[dict]:
    """필터를 SQL로 변환해 records 를 조회. 반환: 앵커 포함 행 dict 목록."""
    import duckdb

    _ensure_index(repo_root)
    where: list[str] = []
    params: list = []

    if property:
        pid = resolve_property_id(property) or property
        where.append("property = ?")
        params.append(pid)
    if not include_extra:
        where.append("NOT property_extra")
    # 수치 범위는 정규화 값 기준(ARCHITECTURE §5·함정4: 뭉개지 않은 값).
    if unit_normalized:
        where.append("value_normalized IS NOT NULL")
    if min_value is not None:
        where.append("value_normalized >= ?")
        params.append(min_value)
    if max_value is not None:
        where.append("value_normalized <= ?")
        params.append(max_value)
    if material:
        where.append("any_mat_key LIKE ?")
        params.append(f"%,{material},%")
    if filler:
        where.append("filler_key LIKE ?")
        params.append(f"%,{filler},%")
    if doc_id:
        where.append("doc_id = ?")
        params.append(doc_id)
    if status:
        where.append("status = ?")
        params.append(status)
    if not include_secondary:
        where.append("NOT secondary")

    sql = f"SELECT {', '.join(_OUT_COLS)} FROM records"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY doc_id, page, table_anchor, row, col"
    if limit:
        sql += f" LIMIT {int(limit)}"

    con = duckdb.connect(str(index_path(repo_root)), read_only=True)
    try:
        cur = con.execute(sql, params)
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        con.close()
    return rows


def _anchor_str(r: dict) -> str:
    return (f"{r['doc_id']} p{r['page']}/{r['table_anchor']}"
            f"[r{r['row']},c{r['col']}]")


def format_rows(rows: list[dict], fmt: str = "table") -> str:
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False, indent=2, default=str)
    if fmt == "yaml":
        return yaml.safe_dump(rows, allow_unicode=True, sort_keys=False)
    # table: 사람이 읽는 요약(앵커·value_raw·정규화값·상태).
    if not rows:
        return "(0 records)"
    lines = [f"{len(rows)} records", ""]
    # conditions는 컴팩트 출력에도 반드시 싣는다 — 같은 property가 average/std_dev로
    # 갈려 별도 레코드가 되는 표에서, 이 열이 없으면 std_dev를 별개 측정치로 오인한다.
    header = f"{'anchor':<34} {'sample':<20} {'property':<18} " \
             f"{'value_raw':<14} {'norm':<12} {'conditions':<16} {'status':<9} flags"
    lines.append(header)
    lines.append("-" * len(header))
    for r in rows:
        norm = "" if r["value_normalized"] is None else \
            f"{r['value_normalized']:g} {r['unit_normalized'] or ''}".strip()
        lines.append(
            f"{_anchor_str(r):<34} {(r['sample'] or '')[:20]:<20} "
            f"{(r['property'] or '')[:18]:<18} {(r['value_raw'] or '')[:14]:<14} "
            f"{norm[:12]:<12} {(r['conditions'] or '')[:16]:<16} "
            f"{(r['status'] or ''):<9} {r['flags'] or ''}")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="물성 레코드 수치·범주 필터")
    ap.add_argument("--property", help="물성 id 또는 별칭(canonical로 resolve)")
    ap.add_argument("--include-extra", action="store_true",
                    help="비핵심(property_extra) 물성도 포함")
    ap.add_argument("--min", type=float, dest="min_value", help="정규화 값 하한")
    ap.add_argument("--max", type=float, dest="max_value", help="정규화 값 상한")
    ap.add_argument("--unit-normalized", action="store_true",
                    help="정규화 값이 있는 행만(단위 통일 비교)")
    ap.add_argument("--material", help="canonical 재료 id (matrix+filler 어디든)")
    ap.add_argument("--filler", help="canonical filler id")
    ap.add_argument("--doc-id")
    ap.add_argument("--status", choices=["confirmed", "draft", "all"],
                    help="기본(미지정)=모든 status. all=명시적 전체(kb-query 스킬 호환)")
    ap.add_argument("--include-secondary", action="store_true",
                    help="표 내 문헌 인용값(secondary)도 포함(기본 제외)")
    ap.add_argument("--format", choices=["table", "json", "yaml"], default="table")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = ap.parse_args()

    rows = run_query(
        args.repo_root, property=args.property, include_extra=args.include_extra,
        min_value=args.min_value, max_value=args.max_value,
        unit_normalized=args.unit_normalized, material=args.material,
        filler=args.filler, doc_id=args.doc_id,
        status=None if args.status == "all" else args.status,
        include_secondary=args.include_secondary, limit=args.limit)
    print(format_rows(rows, args.format))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
