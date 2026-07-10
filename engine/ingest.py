"""인제스트 오케스트레이터 — 유일한 top-level 진입점 (ARCHITECTURE §2, §7).

배치 = 문서 직렬 루프. 세션은 corpus 본문을 읽지 않는다 — 모든 판단은 게이트웨이 안.

두 진입 모드(둘 다 이후 c~f 공유 파이프라인으로 이어짐):
  --src {스테이징|zip}  : ingest_parse.run_ingest(승격 a + 파싱 b + 카드 뼈대) 호출 → c~f
  --corpus {이미 승격됨} : parse_document(재파싱) + write_card_skeleton → c~f
c~f: map_tables(LLM①) → expand(결정) → normalize(LLM② 조건부) → make_card(LLM③,
카드 뼈대에 topics/key_claims/materials 병합) → check·tier(결정) → records.yaml·검수큐.
--dry-run은 호출하지 않고 계획(호출 수·입력 토큰 추정)만 출력한다.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from engine.build_index import build_index
from engine.check_records import check_and_classify
from engine.domain_config import property_ids
from engine.expand_records import expand_document
from engine.llm_gateway import LLMGateway
from engine.ingest_parse import (
    parse_document, register_corpus, run_ingest, write_card_skeleton)
from engine.make_card import build_digest, make_card
from engine.map_tables import build_prompt as build_map_prompt, _table_digest, map_tables
from engine.match_registry import MaterialRegistry
from engine.normalize_materials import load_local_delta, normalize_materials

REPO_ROOT = Path(__file__).resolve().parent.parent


def _doc_dir(doc_id: str) -> Path:
    return REPO_ROOT / "kb" / "docs" / doc_id


def _load_tables(doc_dir: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8"))
            for p in sorted((doc_dir / "tables").glob("*.json"))]


def _merge_card_llm(doc_dir: Path, records: list[dict], llm_part: dict) -> None:
    """LLM topics/key_claims/materials를 기존 카드 뼈대에 **병합**(단일 쓰기 순서).

    뼈대(run_ingest/write_card_skeleton가 쓴 기계 서지 필드)는 보존하고, LLM 판단
    필드만 얹는다. materials는 canonical로 통일(레지스트리 매칭, 미매칭은 원문 유지).
    """
    card_path = doc_dir / "card.yaml"
    card = yaml.safe_load(card_path.read_text(encoding="utf-8")) or {}
    registry = MaterialRegistry()
    mats = {m for r in records for m in r.get("materials", [])}
    for raw in llm_part.get("materials", []):
        mats.add(registry.match_id(raw) or raw)
    card["materials"] = sorted(mats)
    card["topics"] = llm_part.get("topics", [])
    card["key_claims"] = llm_part.get("key_claims", [])
    card["highlight_pages"] = sorted({r["source"]["page"] for r in records})
    card["record_count"] = len(records)
    card_path.write_text(yaml.safe_dump(card, allow_unicode=True, sort_keys=False),
                         encoding="utf-8")


def _write_review_queue(doc_id: str, records: list[dict], tables: list[dict]) -> int:
    """human 티어 레코드를 표 단위로 kb/review/{doc_id}.md에 적재. 반환: 표 수."""
    human = [r for r in records if r.get("review_tier") == "human"]
    review_path = REPO_ROOT / "kb" / "review" / f"{doc_id}.md"
    if not human:
        if review_path.exists():
            review_path.unlink()
        return 0
    by_table: dict[str, list[dict]] = {}
    for r in human:
        by_table.setdefault(r["source"]["table"], []).append(r)
    cap = {t["table_id"]: t.get("caption") for t in tables}

    lines = [f"# 검수 대기열 — {doc_id}", "",
             f"총 {len(human)}개 레코드 / {len(by_table)}개 표. "
             "page_image ↔ grid ↔ 레코드 3단 대조.", ""]
    for tid, recs in sorted(by_table.items()):
        lines.append(f"## {tid} — {cap.get(tid) or ''}")
        for r in recs:
            reasons = ", ".join(r.get("flags", []) + r.get("check_errors", [])) or "정책"
            lines.append(f"- `{r['id']}` {r['sample']} · {r['property']} = "
                         f"`{r['value_raw']}` (사유: {reasons})")
        lines.append("")
    review_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.write_text("\n".join(lines), encoding="utf-8")
    return len(by_table)


def _parse_summary(doc_dir: Path) -> dict:
    """카드 뼈대에서 파싱 요약(pages/tables) 추출 — 반환 리포트용."""
    card = yaml.safe_load((doc_dir / "card.yaml").read_text(encoding="utf-8")) or {}
    return {"pages": card.get("pages"), "tables": card.get("table_count"),
            "figures": card.get("figure_count")}


def run_pipeline(doc_id: str, gateway: LLMGateway, *,
                 model: str = "sonnet", dry_run: bool = False) -> dict:
    """c~f 공유 파이프라인. kb/docs/{doc_id}/(파싱·카드 뼈대 완료 상태)를 읽어 처리."""
    doc_dir = _doc_dir(doc_id)
    tables = _load_tables(doc_dir)
    pids = list(property_ids())

    if dry_run:
        plans = []
        if tables:
            map_prompt = build_map_prompt([_table_digest(t) for t in tables], pids)
            plans.append(gateway.call("map_tables", map_prompt, {"type": "object"},
                                      doc_id=doc_id, model=model))
        card_digest = build_digest(
            (doc_dir / "text.md").read_text(encoding="utf-8"), tables)
        plans.append(gateway.call("make_card", card_digest, {"type": "object"},
                                  doc_id=doc_id, model=model))
        est = sum(p["estimated_input_tokens"] for p in plans)
        return {"doc_id": doc_id, "dry_run": True, "parse": _parse_summary(doc_dir),
                "planned_llm_calls": len(plans) + 1,  # +normalize(조건부)
                "estimated_input_tokens": est, "plans": plans}

    # c. 표 매핑 (LLM ①, 표 없으면 0회).
    map_tables(doc_dir, gateway, pids, model=model)
    tables = _load_tables(doc_dir)

    # d. 결정적 전개.
    registry = MaterialRegistry()
    expanded = expand_document(tables, registry)

    # d'. 미매칭 재료 정규화 (LLM ②, 조건부).
    if expanded.unmatched_materials:
        normalize_materials(doc_dir, expanded.unmatched_materials,
                            registry.materials, gateway, model=model)
    local_delta = load_local_delta(doc_dir)
    if local_delta:
        registry = MaterialRegistry(local_delta=local_delta)
    new_delta_ids = {d["id"] for d in local_delta}

    # e'. 카드 LLM 필드 — 뼈대에 병합.
    llm_card = make_card(doc_dir, gateway, model=model)
    _merge_card_llm(doc_dir, expanded.records, llm_card)

    # e·f. 검증 + 티어 분류.
    summary = check_and_classify(expanded.records, tables, registry, new_delta_ids)

    (doc_dir / "records.yaml").write_text(
        yaml.safe_dump({"doc_id": doc_id, "records": expanded.records},
                       allow_unicode=True, sort_keys=False), encoding="utf-8")
    n_review_tables = _write_review_queue(doc_id, expanded.records, tables)
    # records.yaml이 바뀌었으니 파생 인덱스를 다시 세운다. 안 하면 낡은 인덱스가 그대로
    # 쓰여 방금 인제스트한 문서가 질의에서 "0건"으로 조용히 빠진다(LLM 무관·무비용).
    build_index(REPO_ROOT)

    metrics = json.loads((doc_dir / "metrics.json").read_text(encoding="utf-8"))
    return {
        "doc_id": doc_id,
        "parse": _parse_summary(doc_dir),
        "records": summary,
        "unmatched_materials": expanded.unmatched_materials,
        "review_tables": n_review_tables,
        "llm": metrics["totals"],
    }


def reexpand_document(doc_id: str) -> dict:
    """저장된 mapping으로 d~f(expand·check)만 재실행 — LLM 재호출 없음.

    결정적 로직(단위행 인식 등) 수정 후, map/card LLM 산출을 재사용해 records.yaml을
    재도출한다. 검수 확정(confirmed/rejected)은 재전개로 초기화되니 검수 전 문서에만 쓴다.
    """
    doc_dir = _doc_dir(doc_id)
    tables = _load_tables(doc_dir)
    local_delta = load_local_delta(doc_dir)
    registry = MaterialRegistry(local_delta=local_delta)
    expanded = expand_document(tables, registry)
    new_delta_ids = {d["id"] for d in local_delta}
    summary = check_and_classify(expanded.records, tables, registry, new_delta_ids)
    (doc_dir / "records.yaml").write_text(
        yaml.safe_dump({"doc_id": doc_id, "records": expanded.records},
                       allow_unicode=True, sort_keys=False), encoding="utf-8")
    n_review_tables = _write_review_queue(doc_id, expanded.records, tables)
    build_index(REPO_ROOT)   # 재전개도 records.yaml을 갈아엎는다 — 인덱스를 남기지 않는다.
    return {"doc_id": doc_id, "reexpand": True, "records": summary,
            "unmatched_materials": expanded.unmatched_materials,
            "review_tables": n_review_tables}


def ingest_document(corpus_dir: Path, doc_id: str, gateway: LLMGateway,
                    *, model: str = "sonnet", dry_run: bool = False,
                    doc_type: str = "paper", year: int | None = None,
                    ts: str | None = None) -> dict:
    """--corpus 경로: 이미 승격된 corpus를 재파싱 + 카드 뼈대 → c~f 파이프라인."""
    doc_dir = _doc_dir(doc_id)
    report = parse_document(corpus_dir, doc_dir, doc_id=doc_id)
    write_card_skeleton(corpus_dir, doc_dir, report,
                        doc_type=doc_type, year=year, ts=ts)
    return run_pipeline(doc_id, gateway, model=model, dry_run=dry_run)


def main() -> int:
    ap = argparse.ArgumentParser(description="인제스트: src|corpus → kb/docs")
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument("--corpus", type=Path,
                     help="이미 등록된 corpus/{doc_id}/ 경로(재파싱)")
    grp.add_argument("--src", type=Path,
                     help="스테이징 dir 또는 doxa zip → corpus/{doc_id}/ 승격 후 인제스트")
    grp.add_argument("--reexpand", action="store_true",
                     help="저장된 mapping으로 expand·check만 재실행(LLM 재호출 없음)")
    ap.add_argument("--doc-id", required=True)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--doc-type", default="paper")
    ap.add_argument("--year", type=int, default=None)
    ap.add_argument("--ts", default=None, help="ingested_at 고정값(ISO)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-batch-cost", type=float, default=10.0)
    args = ap.parse_args()

    if args.reexpand:
        result = reexpand_document(args.doc_id)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    gateway = LLMGateway(dry_run=args.dry_run, max_batch_cost_usd=args.max_batch_cost)

    if args.src:
        # a단계 승격 + b단계 파싱 + 카드 뼈대를 ingest_parse.run_ingest에 위임(중복 금지).
        reg = run_ingest(args.src, args.doc_id, repo_root=REPO_ROOT,
                         doc_type=args.doc_type, year=args.year, ts=args.ts)
        result = run_pipeline(args.doc_id, gateway, model=args.model,
                              dry_run=args.dry_run)
        result["register"] = {k: reg[k] for k in
                              ("corpus_dir", "pages", "tables", "cross_validation")}
    else:
        result = ingest_document(args.corpus, args.doc_id, gateway,
                                 model=args.model, dry_run=args.dry_run,
                                 doc_type=args.doc_type, year=args.year, ts=args.ts)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
