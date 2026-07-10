"""검수 확정 플로우 (ARCHITECTURE §2 f·§6). 검수 대화(kb-review 스킬)가 호출하는 CLI.

원칙: 원문 보존(폐기 아닌 rejected 전이), 미검증 확정 금지(전이 전 check_records 재실행),
레지스트리는 append-and-confirm 직렬 병합. 검수 대기열은 남은 draft·human 레코드로 재생성.

CLI 예:
  python -m engine.apply_review --doc satoh2025 --confirm-table p6-t6
  python -m engine.apply_review --doc satoh2025 --confirm-records r-p6-t6-r1-c1,r-p6-t6-r1-c2
  python -m engine.apply_review --doc satoh2025 --reject-records r-p7-t4-r1-c2 --reason "위첨자 오독"
  python -m engine.apply_review --doc satoh2025 --confirm-delta all
  python -m engine.apply_review --doc satoh2025 --finalize
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from engine.build_index import build_index
from engine.check_records import _html_to_text, check_record
from engine.expand_records import extract_composition
from engine.match_registry import MaterialRegistry
from engine.merge_registry import add_synonyms, merge_deltas
from engine.normalize_materials import load_local_delta

REPO_ROOT = Path(__file__).resolve().parent.parent


def _refresh_index(repo_root: Path) -> None:
    """records.yaml을 바꾼 뒤 파생 인덱스를 다시 세운다.

    안 하면 방금 확정·거부한 레코드가 질의에서 낡은 status로 조용히 나온다
    (ingest·reexpand와 같은 계열). 실패는 삼키지 않는다 — 인덱스가 틀린 채로
    "확정됨"을 보고하느니 멈추는 게 낫다.
    """
    build_index(repo_root=repo_root)


# ── 로드·저장 ──────────────────────────────────────────────────────────
def _doc_dir(doc_id: str, repo_root: Path) -> Path:
    return repo_root / "kb" / "docs" / doc_id


def _load_records(doc_dir: Path) -> list[dict]:
    data = yaml.safe_load((doc_dir / "records.yaml").read_text(encoding="utf-8"))
    return data.get("records", [])


def _save_records(doc_dir: Path, doc_id: str, records: list[dict]) -> None:
    (doc_dir / "records.yaml").write_text(
        yaml.safe_dump({"doc_id": doc_id, "records": records},
                       allow_unicode=True, sort_keys=False), encoding="utf-8")


def _load_tables(doc_dir: Path) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8"))
            for p in (doc_dir / "tables").glob("*.json")}


def _registry(doc_dir: Path) -> MaterialRegistry:
    """로컬 델타(아직 미병합 재료 포함)를 얹은 레지스트리 — 재검증 시 draft 재료 해소."""
    return MaterialRegistry(local_delta=load_local_delta(doc_dir))


# ── 재검증 ─────────────────────────────────────────────────────────────
def _recheck(rec: dict, tables: dict[str, dict], registry: MaterialRegistry) -> list[str]:
    """레코드 하나를 결정적 재검증. check_errors 목록 반환(빈=통과)."""
    table = tables.get(rec["source"]["table"], {})
    html_text = _html_to_text(table.get("html_raw", ""))
    grid = table.get("grid", [])
    check_record(rec, html_text, grid, registry)
    return rec.get("check_errors", [])


# ── 검수 대기열 재생성 ─────────────────────────────────────────────────
def _regenerate_queue(doc_id: str, records: list[dict], tables: dict[str, dict],
                      repo_root: Path) -> int:
    """남은 draft·human 레코드로 kb/review/{doc_id}.md 재생성. 비면 파일 삭제. 남은 표 수 반환."""
    pending = [r for r in records
               if r.get("status") == "draft" and r.get("review_tier") == "human"]
    review_path = repo_root / "kb" / "review" / f"{doc_id}.md"
    if not pending:
        if review_path.exists():
            review_path.unlink()
        return 0
    by_table: dict[str, list[dict]] = {}
    for r in pending:
        by_table.setdefault(r["source"]["table"], []).append(r)

    lines = [f"# 검수 대기열 — {doc_id}", "",
             f"총 {len(pending)}개 레코드 / {len(by_table)}개 표. "
             "page_image ↔ grid ↔ 레코드 3단 대조.", ""]
    for tid, recs in sorted(by_table.items()):
        cap = tables.get(tid, {}).get("caption") or ""
        lines.append(f"## {tid} — {cap}")
        for r in recs:
            reasons = ", ".join(r.get("flags", []) + r.get("check_errors", [])) or "정책"
            lines.append(f"- `{r['id']}` {r['sample']} · {r['property']} = "
                         f"`{r['value_raw']}` (사유: {reasons})")
        lines.append("")
    review_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.write_text("\n".join(lines), encoding="utf-8")
    return len(by_table)


def _pending_count(records: list[dict]) -> int:
    return sum(1 for r in records
              if r.get("status") == "draft" and r.get("review_tier") == "human")


# ── 서브커맨드 ─────────────────────────────────────────────────────────
def confirm_table(doc_id: str, table_id: str, *, repo_root: Path = REPO_ROOT) -> dict:
    doc_dir = _doc_dir(doc_id, repo_root)
    records = _load_records(doc_dir)
    tables = _load_tables(doc_dir)
    registry = _registry(doc_dir)

    targets = [r for r in records if r["source"]["table"] == table_id
               and r.get("status") == "draft" and r.get("review_tier") == "human"]
    if not targets:
        return {"ok": False, "reason": f"{table_id}에 검수 대기 레코드가 없다",
                "confirmed": 0, "pending": _pending_count(records)}

    # 전이 전 재검증 — 전건 통과 아니면 거부(미검증 확정 방지).
    failing = [(r["id"], _recheck(r, tables, registry)) for r in targets]
    failing = [(rid, errs) for rid, errs in failing if errs]
    if failing:
        return {"ok": False, "reason": "재검증 실패로 확정 거부", "failing": failing,
                "confirmed": 0, "pending": _pending_count(records)}

    for r in targets:
        r["status"] = "confirmed"
        r["confirmed_by"] = "human"
    _save_records(doc_dir, doc_id, records)
    remaining_tables = _regenerate_queue(doc_id, records, tables, repo_root)
    _refresh_index(repo_root)
    return {"ok": True, "confirmed": len(targets),
            "remaining_review_tables": remaining_tables,
            "pending": _pending_count(records)}


def confirm_records(doc_id: str, ids: list[str], *, repo_root: Path = REPO_ROOT) -> dict:
    doc_dir = _doc_dir(doc_id, repo_root)
    records = _load_records(doc_dir)
    tables = _load_tables(doc_dir)
    registry = _registry(doc_dir)
    by_id = {r["id"]: r for r in records}

    confirmed, skipped = [], []
    for rid in ids:
        rec = by_id.get(rid)
        if rec is None:
            skipped.append({"id": rid, "reason": "존재하지 않음"})
            continue
        if rec.get("status") != "draft":
            skipped.append({"id": rid, "reason": f"draft 아님({rec.get('status')})"})
            continue
        errs = _recheck(rec, tables, registry)
        if errs:  # 부분 통과 허용 — 실패분은 draft 유지.
            skipped.append({"id": rid, "reason": "재검증 실패", "errors": errs})
            continue
        rec["status"] = "confirmed"
        rec["confirmed_by"] = "human"
        confirmed.append(rid)

    _save_records(doc_dir, doc_id, records)
    remaining = _regenerate_queue(doc_id, records, tables, repo_root)
    _refresh_index(repo_root)
    return {"ok": True, "confirmed": confirmed, "skipped": skipped,
            "remaining_review_tables": remaining, "pending": _pending_count(records)}


def reject_records(doc_id: str, ids: list[str], reason: str,
                   *, repo_root: Path = REPO_ROOT) -> dict:
    doc_dir = _doc_dir(doc_id, repo_root)
    records = _load_records(doc_dir)
    tables = _load_tables(doc_dir)
    by_id = {r["id"]: r for r in records}

    rejected, missing = [], []
    for rid in ids:
        rec = by_id.get(rid)
        if rec is None:
            missing.append(rid)
            continue
        # 폐기 아님: 원문 보존 + rejected 전이 + 사유 기록.
        rec["status"] = "rejected"
        rec["confirmed_by"] = None
        rec["review_note"] = reason
        rejected.append(rid)

    _save_records(doc_dir, doc_id, records)
    remaining = _regenerate_queue(doc_id, records, tables, repo_root)
    _refresh_index(repo_root)
    return {"ok": True, "rejected": rejected, "missing": missing,
            "remaining_review_tables": remaining, "pending": _pending_count(records)}


def _backfill_materials(doc_id: str, doc_dir: Path, registry: MaterialRegistry,
                        tables: dict[str, dict], repo_root: Path) -> list[str]:
    """델타 병합 후: new_material_candidate 레코드를 갱신 레지스트리로 조성 재추출.

    해소된(미매칭 0) 레코드는 materials/fillers 되채움 + 플래그 제거 + check_records 재검증.
    미해소분은 플래그 유지(검수에서 드러남). 멱등(이미 해소된 건 플래그가 없어 대상 아님).
    """
    records = _load_records(doc_dir)
    backfilled: list[str] = []
    for rec in records:
        if "new_material_candidate" not in rec.get("flags", []):
            continue
        mats, fillers, unmatched = extract_composition(rec["sample"], registry)
        if unmatched:
            continue  # 아직 미해소 — 플래그 유지
        rec["materials"] = mats
        rec["fillers"] = fillers
        rec["flags"] = [f for f in rec["flags"] if f != "new_material_candidate"]
        _recheck(rec, tables, registry)  # 되채움 후 결정적 재검증
        backfilled.append(rec["id"])
    if backfilled:
        _save_records(doc_dir, doc_id, records)
        _regenerate_queue(doc_id, records, tables, repo_root)
    return backfilled


def confirm_delta(doc_id: str, which: str, *, repo_root: Path = REPO_ROOT) -> dict:
    """registry_delta 확정 병합 + 재료 되채움(직렬, 멱등). which='all' 또는 material_id.

    new_canonical(proposed)은 append 병합하고 source_name을 synonym으로 보강,
    synonym_of(raw_deltas)는 기존 canonical에 synonym 추가. 이후 new_material_candidate
    레코드의 materials/fillers를 갱신 레지스트리로 되채운다.
    """
    doc_dir = _doc_dir(doc_id, repo_root)
    delta_path = doc_dir / "registry_delta.yaml"
    if not delta_path.exists():
        return {"ok": False, "reason": "registry_delta.yaml 없음", "merged": []}
    delta = yaml.safe_load(delta_path.read_text(encoding="utf-8")) or {}
    proposed = delta.get("proposed", [])
    raw = delta.get("raw_deltas", [])
    materials_path = repo_root / "config" / "materials.yaml"

    def _selected_new(d):
        return which == "all" or d.get("id") == which

    def _selected_syn(d):
        return which == "all" or d.get("target_id") == which or d.get("input_name") == which

    # 1. new_canonical append 병합 + source_name synonym 보강.
    to_merge = [d for d in proposed if not d.get("merged") and _selected_new(d)]
    for d in to_merge:
        d["status"] = "confirmed"
        sn = d.get("source_name")
        if sn and sn not in d.get("synonyms", []):
            d.setdefault("synonyms", []).append(sn)
    merge_result = (merge_deltas(to_merge, materials_path=materials_path)
                    if to_merge else {"added": [], "skipped": []})
    for d in to_merge:
        d["merged"] = True

    # 2. synonym_of → 기존 canonical에 synonym 추가.
    syn_targets = [d for d in raw if d.get("action") == "synonym_of"
                   and d.get("target_id") and not d.get("_applied") and _selected_syn(d)]
    additions: dict[str, list[str]] = {}
    for d in syn_targets:
        additions.setdefault(d["target_id"], []).append(d["input_name"])
    syn_result = (add_synonyms(additions, materials_path=materials_path)
                  if additions else {"added": {}, "skipped": []})
    for d in syn_targets:
        d["_applied"] = True

    delta["proposed"] = proposed
    delta["raw_deltas"] = raw
    delta_path.write_text(yaml.safe_dump(delta, allow_unicode=True, sort_keys=False),
                          encoding="utf-8")

    # 3. 갱신 레지스트리(병합된 materials.yaml + 남은 미병합 proposed) 로 되채움.
    remaining_local = [d for d in proposed if not d.get("merged")]
    registry = MaterialRegistry(materials_path=materials_path, local_delta=remaining_local)
    tables = _load_tables(doc_dir)
    backfilled = _backfill_materials(doc_id, doc_dir, registry, tables, repo_root)
    _refresh_index(repo_root)   # 되채운 materials/fillers가 재료 필터에 걸려야 한다

    return {"ok": True, "merged": merge_result["added"],
            "synonyms_added": syn_result["added"], "backfilled": backfilled,
            "pending": _pending_count(_load_records(doc_dir))}


def finalize(doc_id: str, *, repo_root: Path = REPO_ROOT) -> dict:
    doc_dir = _doc_dir(doc_id, repo_root)
    records = _load_records(doc_dir)

    unresolved = [r["id"] for r in records
                  if r.get("status") not in ("confirmed", "rejected")]
    if unresolved:
        return {"ok": False, "reason": "미해결 레코드 존재(confirmed/rejected 아님)",
                "unresolved": len(unresolved)}

    # 델타가 있으면 전부 병합/적용됐는지 확인(new_canonical 병합 + synonym_of 적용).
    delta_path = doc_dir / "registry_delta.yaml"
    if delta_path.exists():
        delta = yaml.safe_load(delta_path.read_text(encoding="utf-8")) or {}
        unmerged = [d["id"] for d in delta.get("proposed", []) if not d.get("merged")]
        unapplied = [d["input_name"] for d in delta.get("raw_deltas", [])
                     if d.get("action") == "synonym_of" and not d.get("_applied")]
        if unmerged or unapplied:
            return {"ok": False, "reason": "미병합/미적용 레지스트리 델타 존재",
                    "unmerged": unmerged, "unapplied_synonyms": unapplied}

    # 카드 status: confirmed.
    card_path = doc_dir / "card.yaml"
    if card_path.exists():
        card = yaml.safe_load(card_path.read_text(encoding="utf-8")) or {}
        card["status"] = "confirmed"
        card_path.write_text(yaml.safe_dump(card, allow_unicode=True, sort_keys=False),
                             encoding="utf-8")

    # 검수 대기열 삭제(이력은 git).
    review_path = repo_root / "kb" / "review" / f"{doc_id}.md"
    if review_path.exists():
        review_path.unlink()

    _refresh_index(repo_root)

    confirmed = sum(1 for r in records if r.get("status") == "confirmed")
    rejected = sum(1 for r in records if r.get("status") == "rejected")
    return {"ok": True, "confirmed": confirmed, "rejected": rejected,
            "index": "rebuilt"}


# ── CLI ────────────────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="검수 확정 플로우")
    ap.add_argument("--doc", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--confirm-table", metavar="TABLE_ID")
    g.add_argument("--confirm-records", metavar="ID,ID,...")
    g.add_argument("--reject-records", metavar="ID,ID,...")
    g.add_argument("--confirm-delta", metavar="MATERIAL_ID|all")
    g.add_argument("--finalize", action="store_true")
    ap.add_argument("--reason", default="", help="--reject-records의 사유")
    args = ap.parse_args(argv)

    if args.confirm_table:
        result = confirm_table(args.doc, args.confirm_table)
    elif args.confirm_records:
        result = confirm_records(args.doc, _split(args.confirm_records))
    elif args.reject_records:
        if not args.reason:
            ap.error("--reject-records에는 --reason이 필요하다")
        result = reject_records(args.doc, _split(args.reject_records), args.reason)
    elif args.confirm_delta:
        result = confirm_delta(args.doc, args.confirm_delta)
    else:
        result = finalize(args.doc)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def _split(csv: str) -> list[str]:
    return [s.strip() for s in csv.split(",") if s.strip()]


if __name__ == "__main__":
    raise SystemExit(main())
