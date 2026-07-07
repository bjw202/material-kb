"""[LLM ②] 미매칭 재료만 canonical 델타 제안 (ARCHITECTURE §2, §4).

미매칭 이름이 있을 때만 1회 호출. 미매칭 0이면 호출 0회(레지스트리가 클수록 0으로
수렴 — 복리). 출력은 registry_delta.yaml (draft) 로 저장, 병합은 검수 확정 시 직렬로.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from engine.llm_gateway import LLMGateway

DELTA_SCHEMA = {
    "type": "object",
    "properties": {
        "deltas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "input_name": {"type": "string"},
                    "action": {"enum": ["new_canonical", "synonym_of", "skip"]},
                    "id": {"type": ["string", "null"]},
                    "name": {"type": ["string", "null"]},
                    "synonyms": {"type": "array", "items": {"type": "string"}},
                    "class": {"enum": ["polymer", "carbon_filler", "metal_filler",
                                       "ceramic_filler", "fiber", "unknown"]},
                    "target_id": {"type": ["string", "null"]},
                    "reason": {"type": ["string", "null"]},
                },
                "required": ["input_name", "action"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["deltas"],
    "additionalProperties": False,
}


def build_prompt(unmatched: list[str], candidates: list[dict]) -> str:
    cand = [{"id": m["id"], "name": m["name"], "class": m["class"],
             "synonyms": m.get("synonyms", [])} for m in candidates]
    return (
        "아래 '미매칭 재료명'을 기존 레지스트리에 편입할 방법을 제안하라.\n"
        "- 기존 항목의 표기 변형이면 action=synonym_of, target_id에 기존 id.\n"
        "- 진짜 신규 재료면 action=new_canonical, id(kebab-case)·name·class·synonyms 제시.\n"
        "- 재료가 아니거나(측정조건·그레이드코드 등) 판단 불가면 action=skip.\n"
        "확실하지 않으면 새 id를 남발하지 말고 synonym_of 또는 skip을 택하라.\n\n"
        f"미매칭 재료명: {unmatched}\n\n"
        f"기존 레지스트리 후보(JSON):\n{cand}"
    )


def normalize_materials(doc_dir: Path, unmatched: list[str], candidates: list[dict],
                        gateway: LLMGateway, *, model: str = "sonnet") -> dict:
    """미매칭 재료 → 델타 제안. registry_delta.yaml에 draft로 저장하고 반환.

    미매칭 0이면 호출하지 않고 빈 델타 반환.
    """
    doc_dir = Path(doc_dir)
    doc_id = doc_dir.name
    if not unmatched:
        return {"deltas": []}

    prompt = build_prompt(unmatched, candidates)
    result = gateway.call("normalize_materials", prompt, DELTA_SCHEMA,
                          doc_id=doc_id, model=model)

    # new_canonical 델타만 레지스트리 편입 후보로 draft 기록 (synonym_of/skip은 참고).
    proposed = []
    for d in result.get("deltas", []):
        if d["action"] == "new_canonical" and d.get("id"):
            proposed.append({
                "id": d["id"],
                "name": d.get("name") or d["input_name"],
                "synonyms": d.get("synonyms", []),
                "class": d.get("class", "unknown"),
                "status": "draft",
                "added_by": f"ingest:{doc_id}",
                "source_name": d["input_name"],
            })
    (doc_dir / "registry_delta.yaml").write_text(
        yaml.safe_dump({"doc_id": doc_id, "proposed": proposed,
                        "raw_deltas": result.get("deltas", [])},
                       allow_unicode=True, sort_keys=False),
        encoding="utf-8")
    return result


def load_local_delta(doc_dir: Path) -> list[dict]:
    """registry_delta.yaml의 proposed(draft 재료)를 로드. 없으면 []."""
    path = Path(doc_dir) / "registry_delta.yaml"
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("proposed", [])
