"""[상태] 세션 시작에 읽는 지식베이스 현황 (ARCHITECTURE §5·§7).

문서별 단계(코퍼스만/파싱/초안/검수대기/확정), 레코드 통계(auto·human confirmed·draft),
레지스트리 크기(confirmed·draft 델타), kb/metrics.jsonl 누적 토큰·비용, 검수 대기열.
파생 인덱스에 의존하지 않고 yaml 원본에서 직접 집계한다.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from engine.build_index import REPO_ROOT, docs_dir


def _load_records(doc_dir: Path) -> list[dict] | None:
    rpath = doc_dir / "records.yaml"
    if not rpath.exists():
        return None
    data = yaml.safe_load(rpath.read_text(encoding="utf-8")) or {}
    return data.get("records", []) or []


def _doc_ids(repo_root: Path) -> list[str]:
    ids: set[str] = set()
    for base in (docs_dir(repo_root), repo_root / "corpus"):
        if base.exists():
            ids.update(p.name for p in base.iterdir() if p.is_dir())
    return sorted(ids)


def _doc_stage(repo_root: Path, doc_id: str) -> dict:
    corpus = (repo_root / "corpus" / doc_id).exists()
    doc_dir = docs_dir(repo_root) / doc_id
    review_file = repo_root / "kb" / "review" / f"{doc_id}.md"
    recs = _load_records(doc_dir) if doc_dir.exists() else None

    info = {"doc_id": doc_id, "corpus": corpus, "n_records": 0, "confirmed": 0,
            "draft": 0, "auto": 0, "human": 0, "review_queued": review_file.exists()}
    if not doc_dir.exists():
        info["stage"] = "corpus_only"
        return info
    if recs is None:
        info["stage"] = "parsed"
        return info

    info["n_records"] = len(recs)
    for r in recs:
        if r.get("status") == "confirmed":
            info["confirmed"] += 1
            if r.get("confirmed_by") == "auto":
                info["auto"] += 1
            elif r.get("confirmed_by") == "human":
                info["human"] += 1
        else:
            info["draft"] += 1
    if review_file.exists() and info["draft"] > 0:
        info["stage"] = "review_pending"
    elif info["n_records"] > 0 and info["draft"] == 0:
        info["stage"] = "confirmed"
    else:
        info["stage"] = "draft"
    return info


def _registry_counts(repo_root: Path) -> dict:
    path = repo_root / "config" / "materials.yaml"
    counts = {"confirmed": 0, "draft": 0}
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for m in data.get("materials", []) or []:
            counts["draft" if m.get("status") == "draft" else "confirmed"] += 1
    # 병합대기 델타 = apply_review.confirm_delta의 병합 추적과 동일 기준.
    #   new_canonical: proposed[] 중 merged 미표시.
    #   synonym_of  : raw_deltas[] 중 target_id 있고 _applied 미표시(중복 방지 위해
    #                 new_canonical raw_deltas는 세지 않고 proposed로만 계수).
    # normalize_materials 산출 스키마: {doc_id, proposed:[...], raw_deltas:[...]}.
    pending = 0
    ddir = docs_dir(repo_root)
    if ddir.exists():
        for doc_dir in ddir.iterdir():
            dpath = doc_dir / "registry_delta.yaml"
            if not dpath.exists():
                continue
            d = yaml.safe_load(dpath.read_text(encoding="utf-8")) or {}
            pending += sum(1 for p in (d.get("proposed") or [])
                           if not p.get("merged"))
            pending += sum(1 for rd in (d.get("raw_deltas") or [])
                           if rd.get("action") == "synonym_of"
                           and rd.get("target_id") and not rd.get("_applied"))
    counts["pending_deltas"] = pending
    return counts


def _metrics_totals(repo_root: Path) -> dict:
    path = repo_root / "kb" / "metrics.jsonl"
    totals = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
    if not path.exists():
        return totals
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("dry_run"):
            continue
        totals["calls"] += 1
        totals["input_tokens"] += e.get("input_tokens", 0)
        totals["output_tokens"] += e.get("output_tokens", 0)
        totals["cost_usd"] += e.get("cost_usd", 0.0)
    totals["cost_usd"] = round(totals["cost_usd"], 6)
    return totals


def status(repo_root: Path = REPO_ROOT) -> dict:
    docs = [_doc_stage(repo_root, d) for d in _doc_ids(repo_root)]
    rec_totals = {"n_records": 0, "confirmed": 0, "draft": 0, "auto": 0, "human": 0}
    for d in docs:
        for k in rec_totals:
            rec_totals[k] += d[k]
    review_queue = [d["doc_id"] for d in docs if d["review_queued"]]
    return {
        "docs": docs,
        "record_totals": rec_totals,
        "registry": _registry_counts(repo_root),
        "metrics": _metrics_totals(repo_root),
        "review_queue": review_queue,
    }


def format_status(st: dict) -> str:
    lines = ["# 지식베이스 상태", ""]
    docs = st["docs"]
    if not docs:
        lines.append("_문서 없음 — /kb-ingest 로 시작._")
        return "\n".join(lines)

    lines.append(f"{'doc_id':<26} {'stage':<15} {'records':>7} "
                 f"{'conf':>5} {'draft':>6} {'auto':>5} {'human':>6}")
    lines.append("-" * 76)
    for d in docs:
        lines.append(
            f"{d['doc_id'][:26]:<26} {d['stage']:<15} {d['n_records']:>7} "
            f"{d['confirmed']:>5} {d['draft']:>6} {d['auto']:>5} {d['human']:>6}")
    t = st["record_totals"]
    lines.append("-" * 76)
    lines.append(f"{'합계':<26} {'':<15} {t['n_records']:>7} "
                 f"{t['confirmed']:>5} {t['draft']:>6} {t['auto']:>5} {t['human']:>6}")
    lines.append("")

    reg = st["registry"]
    lines.append(f"레지스트리: confirmed {reg['confirmed']} · draft {reg['draft']} · "
                 f"병합대기 델타 {reg['pending_deltas']}")
    m = st["metrics"]
    lines.append(f"토큰·비용 누적: 호출 {m['calls']} · 입력 {m['input_tokens']:,} · "
                 f"출력 {m['output_tokens']:,} · ${m['cost_usd']:.4f}")
    q = st["review_queue"]
    lines.append(f"검수 대기열: {len(q)}건" + (f" — {', '.join(q)}" if q else ""))
    lines.append("")
    # 이어하기 제안.
    pending = [d["doc_id"] for d in docs if d["stage"] == "review_pending"]
    parsed = [d["doc_id"] for d in docs if d["stage"] in ("parsed", "draft")]
    if pending:
        lines.append(f"다음: /kb-review {pending[0]} (검수 대기 {len(pending)}건)")
    elif parsed:
        lines.append(f"다음: {parsed[0]} 초안 검토 또는 새 문서 /kb-ingest")
    else:
        lines.append("다음: 새 문서 /kb-ingest 또는 /kb-query 로 질의")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="지식베이스 상태 보고")
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    ap.add_argument("--format", choices=["text", "json"], default="text")
    args = ap.parse_args()
    st = status(args.repo_root)
    print(json.dumps(st, ensure_ascii=False, indent=2) if args.format == "json"
          else format_status(st))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
