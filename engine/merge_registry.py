"""[결정적·직렬] 확정 델타 → config/materials.yaml append 병합 (ARCHITECTURE §2, §4).

append-and-confirm 단조 성장. 파괴적 재빌드 금지. 병합은 검수 확정 시에만, 직렬로.
동일 id·synonym 충돌은 스킵하고 리포트한다.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from engine.match_registry import MaterialRegistry, _normalize_name

REPO_ROOT = Path(__file__).resolve().parent.parent
MATERIALS_PATH = REPO_ROOT / "config" / "materials.yaml"


def merge_deltas(deltas: list[dict], materials_path: Path = MATERIALS_PATH,
                 *, status: str = "confirmed") -> dict:
    """확정 델타를 materials.yaml에 append. 반환: {added, skipped[reason]}."""
    data = yaml.safe_load(materials_path.read_text(encoding="utf-8"))
    materials = data.get("materials", [])
    existing_ids = {m["id"] for m in materials}
    existing_norms: set[str] = set()
    for m in materials:
        for k in [m["name"], m["id"], *m.get("synonyms", [])]:
            existing_norms.add(_normalize_name(k))

    added: list[str] = []
    skipped: list[dict] = []
    for d in deltas:
        did = d["id"]
        if did in existing_ids:
            skipped.append({"id": did, "reason": "id_exists"})
            continue
        name_norm = _normalize_name(d.get("name", did))
        if name_norm in existing_norms:
            skipped.append({"id": did, "reason": "name_collision"})
            continue
        entry = {
            "id": did,
            "name": d.get("name", did),
            "synonyms": d.get("synonyms", []),
            "class": d.get("class", "unknown"),
            "status": status,
            "added_by": d.get("added_by", "merge"),
        }
        materials.append(entry)
        existing_ids.add(did)
        existing_norms.add(name_norm)
        added.append(did)

    if added:
        data["materials"] = materials
        materials_path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
            encoding="utf-8")
    return {"added": added, "skipped": skipped}


def add_synonyms(additions: dict[str, list[str]],
                 materials_path: Path = MATERIALS_PATH) -> dict:
    """기존 재료에 synonym 추가(직렬, 멱등). additions: {material_id: [synonyms]}.

    이미 있는(정규형 동일) synonym·타 재료와 충돌하는 synonym은 스킵. 반환: {added, skipped}.
    """
    data = yaml.safe_load(materials_path.read_text(encoding="utf-8"))
    materials = data.get("materials", [])
    by_id = {m["id"]: m for m in materials}
    # 전역 정규형 → 소유 재료 id (타 재료 synonym 충돌 방지).
    owner: dict[str, str] = {}
    for m in materials:
        for k in [m["name"], m["id"], *m.get("synonyms", [])]:
            owner.setdefault(_normalize_name(k), m["id"])

    added: dict[str, list[str]] = {}
    skipped: list[dict] = []
    for mid, syns in additions.items():
        m = by_id.get(mid)
        if m is None:
            skipped.append({"id": mid, "reason": "target_not_found"})
            continue
        for s in syns:
            norm = _normalize_name(s)
            existing_owner = owner.get(norm)
            if existing_owner == mid:
                continue  # 이미 이 재료의 표기(멱등)
            if existing_owner is not None:
                skipped.append({"synonym": s, "reason": f"owned_by:{existing_owner}"})
                continue
            m.setdefault("synonyms", []).append(s)
            owner[norm] = mid
            added.setdefault(mid, []).append(s)

    if added:
        data["materials"] = materials
        materials_path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
            encoding="utf-8")
    return {"added": added, "skipped": skipped}


def main() -> int:
    ap = argparse.ArgumentParser(description="확정 델타 → materials.yaml 병합")
    ap.add_argument("--delta", type=Path, required=True,
                    help="registry_delta.yaml (proposed 목록 사용)")
    args = ap.parse_args()
    data = yaml.safe_load(args.delta.read_text(encoding="utf-8")) or {}
    result = merge_deltas(data.get("proposed", []))
    print(f"added={result['added']} skipped={result['skipped']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
