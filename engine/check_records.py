"""[결정적] 레코드 검증 + 검수 티어 분류 (ARCHITECTURE §2 stage e·f, §6).

검증: 전사일치(value_raw ⊂ html_raw), 재파싱 일치, 앵커 범위 실재, 재료·물성이
레지스트리(+로컬 델타)에 실재. 그 다음 review_policy로 자동확정 vs 사람검수 분류.
자동확정 레코드만 confirmed_by=auto·status=confirmed로 전이, 나머지는 draft 유지.
"""

from __future__ import annotations

import html
import re

from engine.domain_config import load_properties, load_review_policy
from engine.match_registry import MaterialRegistry
from engine.parse_values import check_range, parse_value


def _html_to_text(html_raw: str) -> str:
    t = re.sub(r"<br\s*/?>", " ", html_raw or "")
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def _collapse(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def check_record(rec: dict, html_text: str, grid: list[list[str]],
                 registry: MaterialRegistry) -> dict:
    """레코드 하나의 결정적 검증. rec에 checks/check_errors를 추가하고 반환."""
    errors: list[str] = []

    # 1) 전사 일치: value_raw가 표 html 텍스트에 실재 (환각 탐지).
    transcription = _collapse(rec["value_raw"]) in _collapse(html_text)
    if not transcription:
        errors.append("transcription_mismatch")

    # 2) 재파싱 일치: value_raw를 다시 파싱해 value가 동일.
    reparsed = parse_value(rec["value_raw"])
    reparse_ok = (reparsed.value == rec.get("value")
                  and reparsed.value_sd == rec.get("value_sd")
                  and reparsed.value_min == rec.get("value_min"))
    if not reparse_ok:
        errors.append("reparse_mismatch")

    # 3) 앵커 범위 실재.
    src = rec["source"]
    anchor_ok = (0 <= src["row"] < len(grid)
                 and 0 <= src["col"] < (len(grid[src["row"]]) if grid else 0))
    if not anchor_ok:
        errors.append("anchor_out_of_range")

    # 4) 재료·물성 레지스트리 실재.
    mats_ok = all(registry.match(mid) or any(m["id"] == mid for m in registry.materials)
                  for mid in rec.get("materials", []))
    prop_ok = rec.get("property_extra") or rec["property"] in load_properties()
    if not mats_ok:
        errors.append("material_not_in_registry")
    if not prop_ok:
        errors.append("property_not_registered")

    # 백스톱: 단위 표기 셀이 값으로 새어 들어온 레코드는 검증 실패.
    unit_like = "unit_like_cell" in rec.get("flags", [])
    if unit_like:
        errors.append("unit_like_cell")

    rec["checks"] = {
        "transcription": transcription,
        "reparse": reparse_ok,
        "anchor": anchor_ok,
        "materials": mats_ok,
        "property": prop_ok,
        "not_unit_like": not unit_like,
    }
    rec["check_errors"] = errors
    return rec


def _record_range_ok(rec: dict) -> bool:
    """레코드 정규화 값이 물성 range_hint 안이면 True (flag_rules 판정용)."""
    return check_range(rec.get("value_normalized"), rec.get("property", "")) is True


def classify_tier(rec: dict, mapping_confidence: str,
                  registry: MaterialRegistry, new_delta_ids: set[str]) -> str:
    """review_policy에 따라 'auto' 또는 'human'. §6.

    자동확정은 아래 전건: 결정적 검증 통과 · 재료가 confirmed(신규 델타 아님) ·
    매핑 confidence=high · 비핵심(property_extra) 아님 · 막는 플래그 없음.
    플래그는 no_flags(무조건 차단)와 flag_rules(조건부, 예 superscript_recovered는
    복구값이 range 안일 때만 허용)로 데이터 주도 판정한다.
    """
    policy = load_review_policy()
    no_flags = set(policy["auto_confirm"]["no_flags"])
    flag_rules = policy.get("flag_rules", {})
    human_always = set(policy.get("human_review_always", []))

    if rec.get("check_errors"):
        return "human"
    mats = rec.get("materials", [])
    if not (mats and all(registry.is_confirmed(mid) and mid not in new_delta_ids
                         for mid in mats)):
        return "human"
    if mapping_confidence != "high":
        return "human"
    # 비핵심 자유문자열 물성은 검수 필수 (§fix3).
    if rec.get("property_extra") and "property_extra" in human_always:
        return "human"

    flags = set(rec.get("flags", []))
    # 신규 canonical(로컬 델타) 참조 또는 미매칭 재료 후보 → 항상 사람검수.
    if "new_material_candidate" in flags or any(mid in new_delta_ids for mid in mats):
        return "human"

    for f in flags:
        if f in no_flags:
            return "human"
        rule = flag_rules.get(f)
        if rule and rule.get("auto_confirm_if") == "range_ok" and not _record_range_ok(rec):
            return "human"
    return "auto"


def check_and_classify(records: list[dict], tables: list[dict],
                       registry: MaterialRegistry,
                       new_delta_ids: set[str] | None = None) -> dict:
    """전 레코드 검증·분류. records를 제자리 갱신하고 요약을 반환."""
    new_delta_ids = new_delta_ids or set()
    # 표별 html 텍스트·grid·mapping confidence 인덱스.
    by_id = {t["table_id"]: t for t in tables}
    html_cache: dict[str, str] = {}

    auto_n = human_n = 0
    for rec in records:
        tid = rec["source"]["table"]
        table = by_id.get(tid, {})
        if tid not in html_cache:
            html_cache[tid] = _html_to_text(table.get("html_raw", ""))
        grid = table.get("grid", [])
        mapping = table.get("mapping") or {}
        conf = mapping.get("confidence", "low")

        check_record(rec, html_cache[tid], grid, registry)
        tier = classify_tier(rec, conf, registry, new_delta_ids)
        rec["review_tier"] = tier
        if tier == "auto":
            rec["status"] = "confirmed"
            rec["confirmed_by"] = "auto"
            auto_n += 1
        else:
            rec["status"] = "draft"
            rec["confirmed_by"] = None
            human_n += 1

    return {
        "total": len(records),
        "auto_confirmed": auto_n,
        "needs_human_review": human_n,
        "with_check_errors": sum(1 for r in records if r.get("check_errors")),
    }
