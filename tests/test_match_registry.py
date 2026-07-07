"""engine/match_registry.py + expand_records 조성 추출."""

from engine.expand_records import extract_composition
from engine.match_registry import (
    MaterialRegistry, find_known, match, match_materials)


# ── 모듈 레벨 match(name) → {id, matched_by} ───────────────────────────
def test_module_match_exact_id():
    assert match("peek") == {"id": "peek", "matched_by": "id"}


def test_module_match_synonym():
    assert match("MWCNT") == {"id": "mwcnt", "matched_by": "id"}
    assert match("multi-walled carbon nanotube") == {
        "id": "mwcnt", "matched_by": "synonym"}


def test_module_match_hyphen_slash_variants():
    # 하이픈/슬래시/대소문자 변형 무시.
    assert match("carbon fibre")["id"] == "carbon-fiber"
    assert match("Carbon-Fiber")["id"] == "carbon-fiber"


def test_module_match_none():
    assert match("unobtainium") is None


def test_module_match_extra_registry():
    delta = [{"id": "novomer", "name": "Novomer", "synonyms": ["NVM"],
              "class": "polymer", "status": "draft"}]
    assert match("NVM", extra_registry=delta) == {"id": "novomer",
                                                   "matched_by": "synonym"}


# ── find_known(text) ───────────────────────────────────────────────────
def test_find_known_multiple():
    hits = find_known("Composite of PP with 30 wt% CF and some GNP filler")
    ids = {h["id"] for h in hits}
    assert {"pp", "carbon-fiber", "graphene-nanoplatelets"} <= ids


def test_find_known_longest_match_wins():
    # 'MWCNT'가 'CNT'보다 우선 — 겹치는 짧은 표기는 버린다.
    hits = find_known("dispersed MWCNT in matrix")
    assert any(h["id"] == "mwcnt" for h in hits)
    assert not any(h["id"] == "carbon-nanotube" and h["text"] == "CNT" for h in hits)


def test_find_known_word_boundary():
    # 'PE'가 'PEEK' 내부를 오탐하지 않는다.
    hits = find_known("PEEK sample")
    assert all(h["id"] != "pe" for h in hits)


def test_match_synonym_and_case():
    reg = MaterialRegistry()
    assert reg.match_id("PEEK") == "peek"
    assert reg.match_id("poly(ether ether ketone)") == "peek"
    assert reg.match_id("carbon fibre") == "carbon-fiber"


def test_unmatched_collected():
    reg = MaterialRegistry()
    matched, unmatched = match_materials(["PEEK", "unobtainium"], reg)
    assert matched["PEEK"] == "peek"
    assert "unobtainium" in unmatched


def test_local_delta_extends():
    reg = MaterialRegistry(local_delta=[
        {"id": "novomer", "name": "Novomer", "synonyms": ["NVM"], "class": "polymer",
         "status": "draft"}])
    assert reg.match_id("NVM") == "novomer"
    assert not reg.is_confirmed("novomer")


def test_composition_matrix_from_label():
    reg = MaterialRegistry()
    mats, fillers, unmatched = extract_composition("PPS + 30 wt% carbon fiber", reg)
    assert "pps" in mats
    assert any(f["material"] == "carbon-fiber" and "30" in f["fraction"] for f in fillers)


def test_grade_code_not_unmatched():
    reg = MaterialRegistry()
    _, _, unmatched = extract_composition("PP/M5", reg)
    # M5는 그레이드 코드 → 미매칭 재료로 잡지 않는다.
    assert "M5" not in unmatched


def test_confirmed_status():
    reg = MaterialRegistry()
    assert reg.is_confirmed("peek")
