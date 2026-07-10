"""engine/apply_review.py — 검수 확정 플로우 (합성 kb/docs 픽스처)."""

import json
from pathlib import Path

import pytest
import yaml

from engine import apply_review as ar


def _rec(rid, table, row, col, sample, value_raw, value, materials, tier="human"):
    return {
        "id": rid, "sample": sample, "materials": materials, "fillers": [],
        "property": "tensile_strength", "property_extra": False,
        "value_raw": value_raw, "value": value, "value_min": None,
        "value_max": None, "value_sd": None, "value_qualifier": None,
        "unit": "MPa", "unit_normalized": "MPa", "value_normalized": value,
        "conditions": None, "secondary": False,
        "source": {"doc": "d", "page": 1, "table": table, "row": row, "col": col},
        "status": "draft", "confirmed_by": None, "review_tier": tier, "flags": [],
    }


def _table(table_id, html, grid):
    return {"table_id": table_id, "doc_id": "d", "page": 1, "caption": f"Table {table_id}",
            "html_raw": html, "grid": grid, "mapping": {"confidence": "high"}}


@pytest.fixture
def doc(tmp_path):
    """doc_id='d' 픽스처: p1-t1(전건 통과 2개) + p2-t1(전사불일치 1개) + 델타 1건."""
    repo = tmp_path
    doc_dir = repo / "kb" / "docs" / "d"
    (doc_dir / "tables").mkdir(parents=True)
    (repo / "config").mkdir(parents=True)

    # 실 config/materials.yaml 시드를 복사(merge 대상 격리).
    src_mat = Path(__file__).resolve().parent.parent / "config" / "materials.yaml"
    (repo / "config" / "materials.yaml").write_text(
        src_mat.read_text(encoding="utf-8"), encoding="utf-8")

    html1 = ("<table><tbody><tr><td>Sample</td><td>Tensile strength</td></tr>"
             "<tr><td>PP</td><td>32.5</td></tr>"
             "<tr><td>PP/CF</td><td>68.1</td></tr></tbody></table>")
    grid1 = [["Sample", "Tensile strength"], ["PP", "32.5"], ["PP/CF", "68.1"]]
    html2 = ("<table><tbody><tr><td>Sample</td><td>Tensile strength</td></tr>"
             "<tr><td>PP</td><td>50.0</td></tr></tbody></table>")
    grid2 = [["Sample", "Tensile strength"], ["PP", "50.0"]]

    for tid, obj in (("p1-t1", _table("p1-t1", html1, grid1)),
                     ("p2-t1", _table("p2-t1", html2, grid2))):
        (doc_dir / "tables" / f"{tid}.json").write_text(
            json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    records = [
        _rec("r-p1-t1-r1-c1", "p1-t1", 1, 1, "PP", "32.5", 32.5, ["pp"]),
        _rec("r-p1-t1-r2-c1", "p1-t1", 2, 1, "PP/CF", "68.1", 68.1, ["pp"]),
        # 전사불일치: value_raw '999.9'가 html2에 없음 → 재검증 실패.
        _rec("r-p2-t1-r1-c1", "p2-t1", 1, 1, "PP", "999.9", 999.9, ["pp"]),
    ]
    _save(doc_dir, records)
    (doc_dir / "card.yaml").write_text(
        yaml.safe_dump({"doc_id": "d", "status": "draft"}, allow_unicode=True),
        encoding="utf-8")
    (doc_dir / "registry_delta.yaml").write_text(
        yaml.safe_dump({"doc_id": "d", "proposed": [
            {"id": "novomer", "name": "Novomer", "synonyms": ["NVM"],
             "class": "polymer", "status": "draft", "added_by": "ingest:d"}]},
            allow_unicode=True), encoding="utf-8")
    (repo / "kb" / "review").mkdir(parents=True)
    (repo / "kb" / "review" / "d.md").write_text("# 검수 대기열 — d\n", encoding="utf-8")
    return repo


def _save(doc_dir, records):
    (doc_dir / "records.yaml").write_text(
        yaml.safe_dump({"doc_id": "d", "records": records}, allow_unicode=True,
                       sort_keys=False), encoding="utf-8")


def _records(repo):
    return yaml.safe_load(
        (repo / "kb" / "docs" / "d" / "records.yaml").read_text(encoding="utf-8"))["records"]


# ── confirm-table ──────────────────────────────────────────────────────
def test_confirm_table_transitions_and_dequeues(doc):
    res = ar.confirm_table("d", "p1-t1", repo_root=doc)
    assert res["ok"] and res["confirmed"] == 2
    recs = {r["id"]: r for r in _records(doc)}
    assert recs["r-p1-t1-r1-c1"]["status"] == "confirmed"
    assert recs["r-p1-t1-r1-c1"]["confirmed_by"] == "human"
    # 대기열엔 p2-t1만 남는다.
    md = (doc / "kb" / "review" / "d.md").read_text(encoding="utf-8")
    assert "p2-t1" in md and "p1-t1" not in md


def test_confirm_table_refuses_on_check_fail(doc):
    res = ar.confirm_table("d", "p2-t1", repo_root=doc)
    assert res["ok"] is False and res["confirmed"] == 0
    assert "transcription_mismatch" in str(res["failing"])
    # 거부됐으니 여전히 draft.
    recs = {r["id"]: r for r in _records(doc)}
    assert recs["r-p2-t1-r1-c1"]["status"] == "draft"


# ── confirm-records 부분 확정 ──────────────────────────────────────────
def test_confirm_records_partial(doc):
    res = ar.confirm_records("d", ["r-p1-t1-r1-c1", "r-p2-t1-r1-c1"], repo_root=doc)
    assert res["confirmed"] == ["r-p1-t1-r1-c1"]
    assert res["skipped"][0]["id"] == "r-p2-t1-r1-c1"
    recs = {r["id"]: r for r in _records(doc)}
    assert recs["r-p1-t1-r1-c1"]["status"] == "confirmed"
    assert recs["r-p2-t1-r1-c1"]["status"] == "draft"  # 실패분은 draft 유지


# ── reject ─────────────────────────────────────────────────────────────
def test_reject_preserves_record(doc):
    res = ar.reject_records("d", ["r-p2-t1-r1-c1"], "위첨자 오독", repo_root=doc)
    assert res["rejected"] == ["r-p2-t1-r1-c1"]
    rec = {r["id"]: r for r in _records(doc)}["r-p2-t1-r1-c1"]
    assert rec["status"] == "rejected" and rec["review_note"] == "위첨자 오독"


# ── delta 병합 멱등 ────────────────────────────────────────────────────
def test_confirm_delta_idempotent(doc):
    res = ar.confirm_delta("d", "all", repo_root=doc)
    assert "novomer" in res["merged"]
    mats = yaml.safe_load((doc / "config" / "materials.yaml").read_text(encoding="utf-8"))
    assert any(m["id"] == "novomer" and m["status"] == "confirmed"
               for m in mats["materials"])
    # 재실행 안전(멱등): 병합할 것 없음.
    res2 = ar.confirm_delta("d", "all", repo_root=doc)
    assert res2["merged"] == []


# ── delta 확정 후 재료 되채움 (E2E 결함 수정) ─────────────────────────
@pytest.fixture
def doc_delta(tmp_path):
    """new_material_candidate 레코드 + new_canonical/synonym_of 델타 픽스처."""
    repo = tmp_path
    doc_dir = repo / "kb" / "docs" / "d2"
    (doc_dir / "tables").mkdir(parents=True)
    (repo / "config").mkdir(parents=True)
    src_mat = Path(__file__).resolve().parent.parent / "config" / "materials.yaml"
    (repo / "config" / "materials.yaml").write_text(
        src_mat.read_text(encoding="utf-8"), encoding="utf-8")

    html = ("<table><tbody><tr><td>Sample</td><td>Conductivity</td></tr>"
            "<tr><td>HTS40_NC (Nickel coated)</td><td>1200</td></tr>"
            "<tr><td>PAN_54.9</td><td>0.5</td></tr></tbody></table>")
    grid = [["Sample", "Conductivity"],
            ["HTS40_NC (Nickel coated)", "1200"], ["PAN_54.9", "0.5"]]
    (doc_dir / "tables" / "p1-t1.json").write_text(
        json.dumps({"table_id": "p1-t1", "doc_id": "d2", "page": 1,
                    "caption": "Table 1", "html_raw": html, "grid": grid,
                    "mapping": {"confidence": "high"}}, ensure_ascii=False),
        encoding="utf-8")

    def cand(rid, row, sample, vr, v):
        r = _rec(rid, "p1-t1", row, 1, sample, vr, v, [])
        r["property"] = "electrical_conductivity"
        r["unit"] = "S/m"; r["unit_normalized"] = "S/m"; r["value_normalized"] = v
        r["flags"] = ["new_material_candidate"]
        return r

    records = [cand("r-p1-t1-r1-c1", 1, "HTS40_NC (Nickel coated)", "1200", 1200.0),
               cand("r-p1-t1-r2-c1", 2, "PAN_54.9", "0.5", 0.5)]
    _save(doc_dir, records)
    (doc_dir / "registry_delta.yaml").write_text(yaml.safe_dump({
        "doc_id": "d2",
        "proposed": [{"id": "nickel-coated-carbon-fiber",
                      "name": "nickel-coated carbon fiber",
                      "synonyms": ["NCCF", "Ni-coated carbon fiber"], "class": "fiber",
                      "status": "draft", "added_by": "ingest:d2",
                      "source_name": "HTS40_NC (Nickel coated)"}],
        "raw_deltas": [
            {"input_name": "HTS40_NC (Nickel coated)", "action": "new_canonical",
             "id": "nickel-coated-carbon-fiber", "target_id": None},
            {"input_name": "PAN_54.9", "action": "synonym_of", "id": None,
             "target_id": "carbon-fiber"}],
    }, allow_unicode=True), encoding="utf-8")
    (repo / "kb" / "review").mkdir(parents=True)
    return repo


def test_confirm_delta_backfills_materials(doc_delta):
    # 확정 전: materials 비어있음.
    before = {r["id"]: r for r in yaml.safe_load(
        (doc_delta / "kb" / "docs" / "d2" / "records.yaml").read_text())["records"]}
    assert before["r-p1-t1-r1-c1"]["materials"] == []
    assert before["r-p1-t1-r2-c1"]["materials"] == []

    res = ar.confirm_delta("d2", "all", repo_root=doc_delta)
    assert "nickel-coated-carbon-fiber" in res["merged"]
    assert "carbon-fiber" in res["synonyms_added"]  # PAN_54.9 → carbon-fiber synonym
    assert set(res["backfilled"]) == {"r-p1-t1-r1-c1", "r-p1-t1-r2-c1"}

    after = {r["id"]: r for r in yaml.safe_load(
        (doc_delta / "kb" / "docs" / "d2" / "records.yaml").read_text())["records"]}
    # new_canonical: source_name synonym으로 되채워짐.
    assert after["r-p1-t1-r1-c1"]["materials"] == ["nickel-coated-carbon-fiber"]
    # synonym_of: 기존 canonical로 되채워짐.
    assert after["r-p1-t1-r2-c1"]["materials"] == ["carbon-fiber"]
    # 플래그 제거 + 재검증 통과.
    for r in after.values():
        assert "new_material_candidate" not in r["flags"]
        assert r["check_errors"] == []


def test_confirm_delta_backfill_idempotent(doc_delta):
    ar.confirm_delta("d2", "all", repo_root=doc_delta)
    res2 = ar.confirm_delta("d2", "all", repo_root=doc_delta)
    # 재실행: 병합·synonym·되채움 모두 없음.
    assert res2["merged"] == [] and res2["synonyms_added"] == {}
    assert res2["backfilled"] == []


# ── 파생 인덱스 갱신 ───────────────────────────────────────────────────
# 검수 확정은 records.yaml의 status를 바꾼다. 인덱스를 다시 세우지 않으면 방금 확정한
# 레코드가 --status confirmed 질의에서 조용히 빠진다(ingest/reexpand와 같은 계열의 버그).
def _confirmed_ids(repo) -> list[str]:
    from engine.query_records import run_query
    return [r["record_id"] for r in run_query(repo, status="confirmed")]


def _draft_ids(repo) -> list[str]:
    from engine.query_records import run_query
    return [r["record_id"] for r in run_query(repo, status="draft")]


def test_confirm_table_refreshes_index(doc):
    from engine.build_index import build_index
    build_index(doc)                      # 낡은 인덱스가 있는 상황 재현
    assert _confirmed_ids(doc) == []

    ar.confirm_table("d", "p1-t1", repo_root=doc)
    assert sorted(_confirmed_ids(doc)) == ["r-p1-t1-r1-c1", "r-p1-t1-r2-c1"]


def test_confirm_records_refreshes_index(doc):
    from engine.build_index import build_index
    build_index(doc)
    ar.confirm_records("d", ["r-p1-t1-r1-c1"], repo_root=doc)
    assert _confirmed_ids(doc) == ["r-p1-t1-r1-c1"]


def test_reject_records_refreshes_index(doc):
    from engine.build_index import build_index
    build_index(doc)
    assert "r-p2-t1-r1-c1" in _draft_ids(doc)

    ar.reject_records("d", ["r-p2-t1-r1-c1"], "위첨자 오독", repo_root=doc)
    # rejected는 draft에서도 confirmed에서도 빠진다(원문은 records.yaml에 보존).
    assert "r-p2-t1-r1-c1" not in _draft_ids(doc)
    assert "r-p2-t1-r1-c1" not in _confirmed_ids(doc)


def test_confirm_delta_refreshes_index(doc_delta):
    """델타 병합의 materials 되채움도 인덱스에 반영된다."""
    from engine.build_index import build_index
    from engine.query_records import run_query
    build_index(doc_delta)
    # 되채움 전: materials가 비어 있어 재료 필터에 걸리지 않는다.
    assert run_query(doc_delta, material="nickel-coated-carbon-fiber") == []

    ar.confirm_delta("d2", "all", repo_root=doc_delta)
    rows = run_query(doc_delta, material="nickel-coated-carbon-fiber")
    assert [r["record_id"] for r in rows] == ["r-p1-t1-r1-c1"]


def test_confirm_table_no_index_refresh_on_refusal(doc):
    """재검증 실패로 확정을 거부하면 인덱스도 건드리지 않는다."""
    from engine.build_index import build_index, index_path
    build_index(doc)
    before = index_path(doc).stat().st_mtime_ns

    res = ar.confirm_table("d", "p2-t1", repo_root=doc)
    assert res["ok"] is False
    assert index_path(doc).stat().st_mtime_ns == before


# ── finalize ───────────────────────────────────────────────────────────
def test_finalize_refuses_when_pending(doc):
    res = ar.finalize("d", repo_root=doc)
    assert res["ok"] is False and res["unresolved"] == 3


def test_finalize_success(doc):
    ar.confirm_table("d", "p1-t1", repo_root=doc)
    ar.reject_records("d", ["r-p2-t1-r1-c1"], "오독", repo_root=doc)
    ar.confirm_delta("d", "all", repo_root=doc)
    res = ar.finalize("d", repo_root=doc)
    assert res["ok"] and res["confirmed"] == 2 and res["rejected"] == 1
    card = yaml.safe_load((doc / "kb" / "docs" / "d" / "card.yaml").read_text(encoding="utf-8"))
    assert card["status"] == "confirmed"
    assert not (doc / "kb" / "review" / "d.md").exists()
    # 인덱스 재빌드는 필수다 — 실패를 삼키고 "확정됨"을 보고하면 안 된다.
    assert res["index"] == "rebuilt"
    assert sorted(_confirmed_ids(doc)) == ["r-p1-t1-r1-c1", "r-p1-t1-r2-c1"]
