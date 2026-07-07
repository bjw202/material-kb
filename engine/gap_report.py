"""[결정적] 커버리지 매트릭스 + 모순 탐지 (ARCHITECTURE §5). 갭 = 1급 출력.

(a) 커버리지: 코퍼스에 등장한 canonical 재료 × 핵심 물성 20종에서 레코드
    존재/confirmed/draft/없음. (b) 모순: 같은 조성(재료+필러)·물성에서 confirmed
    정규화 값들이 배수 임계(기본 ×10) 이상 상충하는 쌍을 양쪽 앵커와 함께 나열.
    (c) 요약: 문서 수는 많은데 특정 핵심 물성이 0건인 빈칸 상위.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path

from engine.build_index import REPO_ROOT, load_all_records
from engine.domain_config import load_properties, property_ids

DEFAULT_CONTRADICTION_FACTOR = 10.0


def _record_materials(rec: dict) -> list[str]:
    """레코드의 canonical 재료(matrix + filler) 목록."""
    mats = list(rec.get("materials", []) or [])
    mats += [f.get("material") for f in (rec.get("fillers") or []) if f.get("material")]
    return [m for m in mats if m]


def _composition_sig(rec: dict) -> tuple:
    """모순 판정용 조성 시그니처(재료 집합 + 필러 함량 + 물성)."""
    matrix = tuple(sorted(rec.get("materials", []) or []))
    fillers = tuple(sorted(f"{f.get('material')}:{f.get('fraction')}"
                           for f in (rec.get("fillers") or [])))
    return (matrix, fillers, rec.get("property"))


def coverage_matrix(records: list[dict], core_props: list[str]) -> dict:
    """(material, property) → {confirmed, draft} 카운트 + 재료별 문서 집합."""
    cell: dict[tuple, dict] = defaultdict(lambda: {"confirmed": 0, "draft": 0})
    mat_docs: dict[str, set] = defaultdict(set)
    core = set(core_props)
    for rec in records:
        mats = _record_materials(rec)
        for m in mats:
            mat_docs[m].add(rec.get("doc_id"))
        prop = rec.get("property")
        if prop not in core:
            continue
        bucket = "confirmed" if rec.get("status") == "confirmed" else "draft"
        for m in mats:
            cell[(m, prop)][bucket] += 1
    return {"cell": cell, "mat_docs": mat_docs}


def find_contradictions(records: list[dict],
                        factor: float = DEFAULT_CONTRADICTION_FACTOR) -> list[dict]:
    """같은 조성·물성의 confirmed 정규화 값이 factor배 이상 벌어지는 쌍."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for rec in records:
        if rec.get("secondary") or rec.get("status") != "confirmed":
            continue
        v = rec.get("value_normalized")
        if v is None:
            continue
        groups[_composition_sig(rec)].append(rec)

    out: list[dict] = []
    for (matrix, fillers, prop), recs in groups.items():
        if len(recs) < 2:
            continue
        lo = min(recs, key=lambda r: r["value_normalized"])
        hi = max(recs, key=lambda r: r["value_normalized"])
        lo_v, hi_v = lo["value_normalized"], hi["value_normalized"]
        if lo_v is None or lo_v <= 0:
            continue
        if hi_v / lo_v >= factor:
            out.append({
                "materials": list(matrix), "fillers": list(fillers),
                "property": prop, "ratio": round(hi_v / lo_v, 2),
                "low": _cite(lo), "high": _cite(hi),
            })
    out.sort(key=lambda d: d["ratio"], reverse=True)
    return out


def _cite(rec: dict) -> dict:
    src = rec.get("source", {})
    return {
        "value_normalized": rec.get("value_normalized"),
        "value_raw": rec.get("value_raw"),
        "unit_normalized": rec.get("unit_normalized"),
        "sample": rec.get("sample"),
        "anchor": {"doc": rec.get("doc_id"), "page": src.get("page"),
                   "table": src.get("table"), "row": src.get("row"),
                   "col": src.get("col")},
    }


def summarize_gaps(cov: dict, core_props: list[str], top: int = 10) -> list[dict]:
    """문서 수 많은 재료인데 핵심 물성 0건인 빈칸 상위."""
    cell, mat_docs = cov["cell"], cov["mat_docs"]
    ranked = sorted(mat_docs.items(), key=lambda kv: len(kv[1]), reverse=True)
    out: list[dict] = []
    for mat, docs in ranked[:top]:
        missing = [p for p in core_props
                   if cell[(mat, p)]["confirmed"] == 0 and cell[(mat, p)]["draft"] == 0]
        if missing:
            out.append({"material": mat, "n_docs": len(docs),
                        "missing_core_properties": missing})
    return out


def _cell_symbol(c: dict) -> str:
    if c["confirmed"]:
        return f"C{c['confirmed']}"
    if c["draft"]:
        return f"d{c['draft']}"
    return "·"


def build_markdown(records: list[dict], factor: float) -> str:
    core_props = list(property_ids())
    props_meta = load_properties()
    cov = coverage_matrix(records, core_props)
    cell, mat_docs = cov["cell"], cov["mat_docs"]
    contradictions = find_contradictions(records, factor)
    gaps = summarize_gaps(cov, core_props)

    materials = sorted(mat_docs, key=lambda m: (-len(mat_docs[m]), m))
    lines = ["# 갭 리포트", "",
             f"레코드 {len(records)}건 · 재료 {len(materials)}종 · "
             f"핵심 물성 {len(core_props)}종 · 모순 임계 ×{factor:g}", "",
             "범례: `C{n}`=confirmed n건 · `d{n}`=draft만 n건 · `·`=없음", ""]

    # (a) 커버리지 매트릭스(핵심 물성은 폭이 커 축약 헤더 사용).
    lines.append("## 커버리지 매트릭스 (재료 × 핵심 물성)")
    lines.append("")
    short = {p: props_meta.get(p, {}).get("name_ko", p) for p in core_props}
    lines.append("| 재료(문서수) | " + " | ".join(short[p] for p in core_props) + " |")
    lines.append("|" + "---|" * (len(core_props) + 1))
    for m in materials:
        row = [f"{m}({len(mat_docs[m])})"]
        row += [_cell_symbol(cell[(m, p)]) for p in core_props]
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # (b) 모순.
    lines.append("## 모순 탐지")
    lines.append("")
    if not contradictions:
        lines.append("_confirmed 값 간 배수 임계 초과 상충 없음._")
    else:
        for c in contradictions:
            comp = "+".join(c["materials"]) + (
                " / " + ", ".join(c["fillers"]) if c["fillers"] else "")
            lines.append(f"- **{comp or '(무재료)'} · {c['property']}** — ×{c['ratio']} 차:")
            for side in ("low", "high"):
                s = c[side]
                a = s["anchor"]
                lines.append(
                    f"  - {side}: `{s['value_raw']}` "
                    f"(정규화 {s['value_normalized']:g} {s['unit_normalized'] or ''}) "
                    f"@ {a['doc']} p{a['page']}/{a['table']}[r{a['row']},c{a['col']}] "
                    f"· {s['sample']}")
    lines.append("")

    # (c) 빈칸 요약.
    lines.append("## 빈칸 상위 (문서 수 대비 핵심 물성 결측)")
    lines.append("")
    if not gaps:
        lines.append("_핵심 물성 결측 상위 없음._")
    else:
        for g in gaps:
            miss = ", ".join(short[p] for p in g["missing_core_properties"])
            lines.append(f"- **{g['material']}** (문서 {g['n_docs']}편): {miss}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="갭 리포트: 커버리지 매트릭스 + 모순 탐지")
    ap.add_argument("--contradiction-factor", type=float,
                    default=DEFAULT_CONTRADICTION_FACTOR)
    ap.add_argument("--out", type=Path, help="markdown 저장 경로(예: kb/gap_report.md)")
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = ap.parse_args()

    records = load_all_records(args.repo_root)
    md = build_markdown(records, args.contradiction_factor)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(md, encoding="utf-8")
        print(f"갭 리포트 저장: {args.out}")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
