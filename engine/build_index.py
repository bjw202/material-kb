"""[파생] kb/docs/*/records.yaml + card.yaml → kb/index/records.duckdb (ARCHITECTURE §5).

인덱스는 파생물 — 전체 삭제 후 재생성하며 커밋하지 않는다(.gitignore: kb/index/).
records 테이블은 레코드를 평탄화(앵커·flags 배열은 문자열 join), cards 테이블은 라우팅
필드만 담는다. 레코드의 실제 필드는 engine/expand_records.py·check_records.py 스키마에서
도출했다.

이 모듈의 로더(load_all_records/load_all_cards)는 gap_report·kb_status도 재사용한다.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- #
# 공용 로더 (yaml 원본 = 진실. duckdb는 파생 질의용)
# --------------------------------------------------------------------------- #
def docs_dir(repo_root: Path = REPO_ROOT) -> Path:
    return repo_root / "kb" / "docs"


def load_all_records(repo_root: Path = REPO_ROOT) -> list[dict]:
    """모든 kb/docs/*/records.yaml 레코드에 doc_id를 주입해 평탄 리스트로 반환."""
    out: list[dict] = []
    ddir = docs_dir(repo_root)
    if not ddir.exists():
        return out
    for doc_dir in sorted(p for p in ddir.iterdir() if p.is_dir()):
        rpath = doc_dir / "records.yaml"
        if not rpath.exists():
            continue
        data = yaml.safe_load(rpath.read_text(encoding="utf-8")) or {}
        doc_id = data.get("doc_id", doc_dir.name)
        for rec in data.get("records", []) or []:
            rec.setdefault("source", {}).setdefault("doc", doc_id)
            rec["doc_id"] = rec["source"].get("doc", doc_id)
            out.append(rec)
    return out


def load_all_cards(repo_root: Path = REPO_ROOT) -> list[dict]:
    """모든 kb/docs/*/card.yaml 을 리스트로 반환(없으면 건너뜀)."""
    out: list[dict] = []
    ddir = docs_dir(repo_root)
    if not ddir.exists():
        return out
    for doc_dir in sorted(p for p in ddir.iterdir() if p.is_dir()):
        cpath = doc_dir / "card.yaml"
        if not cpath.exists():
            continue
        card = yaml.safe_load(cpath.read_text(encoding="utf-8")) or {}
        card.setdefault("doc_id", doc_dir.name)
        out.append(card)
    return out


# --------------------------------------------------------------------------- #
# 평탄화 헬퍼 (records/cards 공용 — query_records 도 동일 형태를 기대)
# --------------------------------------------------------------------------- #
def _sentinel(ids: list[str]) -> str:
    """',a,b,' 형태 — LIKE '%,id,%' 로 정확 매칭하기 위한 경계 콤마."""
    return "," + ",".join(ids) + "," if ids else ","


def record_row(rec: dict) -> dict:
    """레코드 → records 테이블 1행(평탄 dict)."""
    src = rec.get("source", {})
    matrix = list(rec.get("materials", []) or [])
    fillers = rec.get("fillers", []) or []
    filler_ids = [f.get("material") for f in fillers if f.get("material")]
    return {
        "record_id": rec.get("id"),
        "doc_id": rec.get("doc_id") or src.get("doc"),
        "sample": rec.get("sample"),
        "property": rec.get("property"),
        "property_extra": bool(rec.get("property_extra")),
        "materials": ", ".join(matrix),
        "fillers": "; ".join(f"{f.get('material')}:{f.get('fraction')}"
                              for f in fillers),
        "mat_key": _sentinel(matrix),
        "filler_key": _sentinel(filler_ids),
        "any_mat_key": _sentinel(matrix + filler_ids),
        "value": _num(rec.get("value")),
        "value_min": _num(rec.get("value_min")),
        "value_max": _num(rec.get("value_max")),
        "value_sd": _num(rec.get("value_sd")),
        "value_qualifier": rec.get("value_qualifier"),
        "unit": rec.get("unit"),
        "unit_normalized": rec.get("unit_normalized"),
        "value_normalized": _num(rec.get("value_normalized")),
        "conditions": rec.get("conditions"),
        "secondary": bool(rec.get("secondary")),
        "status": rec.get("status"),
        "confirmed_by": rec.get("confirmed_by"),
        "review_tier": rec.get("review_tier"),
        "flags": ",".join(rec.get("flags", []) or []),
        "check_errors": ",".join(rec.get("check_errors", []) or []),
        "value_raw": rec.get("value_raw"),
        "page": _int(src.get("page")),
        "table_anchor": src.get("table"),
        "row": _int(src.get("row")),
        "col": _int(src.get("col")),
    }


def card_row(card: dict, n_records: int) -> dict:
    stats = card.get("stats", {}) or {}
    return {
        "doc_id": card.get("doc_id"),
        "doc_type": card.get("doc_type"),
        "title": card.get("title"),
        "year": _int(card.get("year")),
        "materials": ", ".join(card.get("materials", []) or []),
        "topics": ", ".join(card.get("topics", []) or []),
        "n_tables": _int(stats.get("n_tables", card.get("table_count"))),
        "n_records": n_records,
    }


def _num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _int(v):
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


_RECORD_COLS = [
    ("record_id", "VARCHAR"), ("doc_id", "VARCHAR"), ("sample", "VARCHAR"),
    ("property", "VARCHAR"), ("property_extra", "BOOLEAN"),
    ("materials", "VARCHAR"), ("fillers", "VARCHAR"),
    ("mat_key", "VARCHAR"), ("filler_key", "VARCHAR"), ("any_mat_key", "VARCHAR"),
    ("value", "DOUBLE"), ("value_min", "DOUBLE"), ("value_max", "DOUBLE"),
    ("value_sd", "DOUBLE"), ("value_qualifier", "VARCHAR"),
    ("unit", "VARCHAR"), ("unit_normalized", "VARCHAR"), ("value_normalized", "DOUBLE"),
    ("conditions", "VARCHAR"), ("secondary", "BOOLEAN"),
    ("status", "VARCHAR"), ("confirmed_by", "VARCHAR"), ("review_tier", "VARCHAR"),
    ("flags", "VARCHAR"), ("check_errors", "VARCHAR"), ("value_raw", "VARCHAR"),
    ("page", "INTEGER"), ("table_anchor", "VARCHAR"), ("row", "INTEGER"),
    ("col", "INTEGER"),
]
_CARD_COLS = [
    ("doc_id", "VARCHAR"), ("doc_type", "VARCHAR"), ("title", "VARCHAR"),
    ("year", "INTEGER"), ("materials", "VARCHAR"), ("topics", "VARCHAR"),
    ("n_tables", "INTEGER"), ("n_records", "INTEGER"),
]

RECORD_COL_NAMES = [c for c, _ in _RECORD_COLS]
CARD_COL_NAMES = [c for c, _ in _CARD_COLS]


def index_path(repo_root: Path = REPO_ROOT) -> Path:
    return repo_root / "kb" / "index" / "records.duckdb"


def build_index(repo_root: Path = REPO_ROOT) -> dict:
    """kb/docs → kb/index/records.duckdb 재구축(전체 삭제 후 재생성). 요약 반환."""
    import duckdb

    db = index_path(repo_root)
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()  # 파생 인덱스는 멱등 재빌드 — 통째로 새로.

    records = load_all_records(repo_root)
    cards = load_all_cards(repo_root)
    recs_by_doc: dict[str, int] = {}
    for r in records:
        recs_by_doc[r.get("doc_id")] = recs_by_doc.get(r.get("doc_id"), 0) + 1

    con = duckdb.connect(str(db))
    try:
        con.execute("CREATE TABLE records (%s)" %
                    ", ".join(f"{c} {t}" for c, t in _RECORD_COLS))
        con.execute("CREATE TABLE cards (%s)" %
                    ", ".join(f"{c} {t}" for c, t in _CARD_COLS))
        if records:
            rows = [[record_row(r)[c] for c in RECORD_COL_NAMES] for r in records]
            ph = ", ".join(["?"] * len(RECORD_COL_NAMES))
            con.executemany(f"INSERT INTO records VALUES ({ph})", rows)
        if cards:
            rows = [[card_row(c, recs_by_doc.get(c.get("doc_id"), 0))[k]
                     for k in CARD_COL_NAMES] for c in cards]
            ph = ", ".join(["?"] * len(CARD_COL_NAMES))
            con.executemany(f"INSERT INTO cards VALUES ({ph})", rows)
    finally:
        con.close()

    return {
        "index": str(db.relative_to(repo_root)),
        "n_docs": len(cards),
        "n_records": len(records),
        "n_docs_with_records": len(recs_by_doc),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="파생 인덱스 재구축: kb/docs → kb/index")
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = ap.parse_args()
    summary = build_index(args.repo_root)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
