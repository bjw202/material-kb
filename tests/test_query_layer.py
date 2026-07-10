"""질의·갭분석 계층 — 합성 픽스처(문서 2개, 레코드 ~20개)로 검증.

kb/docs 실물이 없으므로 expand_records/check_records 스키마대로 레코드를 합성한다:
confirmed/draft, secondary, property_extra, 교차문서 모순 쌍 1개, 빈칸 포함.
"""

import yaml
import pytest

from engine import build_index as bi
from engine import gap_report as gr
from engine import kb_status as ks
from engine.query_records import format_rows, run_query


def _rec(rid, doc, page, table, row, col, sample, materials, fillers, prop,
         value_raw, value_norm, unit_norm, *, status="confirmed",
         confirmed_by="auto", secondary=False, extra=False, flags=None):
    return {
        "id": rid, "sample": sample,
        "materials": materials, "fillers": fillers,
        "property": prop, "property_extra": extra,
        "value_raw": value_raw, "value": value_norm,
        "value_min": None, "value_max": None, "value_sd": None,
        "value_qualifier": None,
        "unit": unit_norm, "unit_normalized": unit_norm,
        "value_normalized": value_norm,
        "conditions": None, "secondary": secondary,
        "source": {"doc": doc, "page": page, "table": table, "row": row, "col": col},
        "status": status, "confirmed_by": confirmed_by if status == "confirmed" else None,
        "review_tier": "auto" if status == "confirmed" else "human",
        "flags": flags or [],
    }


def _write_doc(root, doc_id, records, card):
    d = root / "kb" / "docs" / doc_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "records.yaml").write_text(
        yaml.safe_dump({"doc_id": doc_id, "records": records}, allow_unicode=True),
        encoding="utf-8")
    (d / "card.yaml").write_text(
        yaml.safe_dump(card, allow_unicode=True), encoding="utf-8")


@pytest.fixture
def kb(tmp_path):
    A = [
        _rec("r-a1", "docA", 3, "p3-t1", 1, 1, "PP", ["pp"], [],
             "thermal_conductivity", "0.42", 0.42, "W/(m*K)"),
        _rec("r-a2", "docA", 3, "p3-t1", 2, 1, "PP + 5 wt% GNP", ["pp"],
             [{"material": "graphene-nanoplatelets", "fraction": "5 wt%"}],
             "thermal_conductivity", "1.5", 1.5, "W/(m*K)"),
        _rec("r-a3", "docA", 3, "p3-t1", 3, 1, "PP + 10 wt% GNP", ["pp"],
             [{"material": "graphene-nanoplatelets", "fraction": "10 wt%"}],
             "thermal_conductivity", "3.0", 3.0, "W/(m*K)"),
        _rec("r-a4", "docA", 4, "p4-t2", 1, 1, "PP", ["pp"], [],
             "electrical_conductivity", "1e-12", 1e-12, "S/m"),
        _rec("r-a5", "docA", 4, "p4-t2", 2, 2, "PP", ["pp"], [],
             "tensile_strength", "32.5", 32.5, "MPa",
             status="draft", flags=["mapping_low_confidence"]),
        _rec("r-a6", "docA", 3, "p3-t1", 4, 1, "PP (lit.)", ["pp"], [],
             "thermal_conductivity", "0.50", 0.50, "W/(m*K)", secondary=True),
        _rec("r-a7", "docA", 5, "p5-t3", 1, 1, "PP", ["pp"], [],
             "xrd_alpha_ratio", "0.80", 0.80, None, status="draft", extra=True),
        # 모순 쌍(저) — epoxy + 30wt% BN, thermal_conductivity, 정규화 1.0.
        _rec("r-a8", "docA", 6, "p6-t4", 1, 1, "epoxy + 30 wt% BN", ["epoxy"],
             [{"material": "boron-nitride", "fraction": "30 wt%"}],
             "thermal_conductivity", "1.0", 1.0, "W/(m*K)"),
    ]
    B = [
        _rec("r-b1", "docB", 2, "p2-t1", 1, 1, "PA", ["pa"], [],
             "tensile_strength", "80", 80.0, "MPa"),
        _rec("r-b2", "docB", 2, "p2-t1", 2, 1, "PA + 20 wt% CF", ["pa"],
             [{"material": "carbon-fiber", "fraction": "20 wt%"}],
             "tensile_strength", "150", 150.0, "MPa"),
        _rec("r-b3", "docB", 2, "p2-t1", 1, 2, "PA", ["pa"], [],
             "tensile_modulus", "3.0", 3.0, "GPa"),
        _rec("r-b4", "docB", 3, "p3-t2", 1, 1, "PA", ["pa"], [],
             "thermal_conductivity", "0.30", 0.30, "W/(m*K)", status="draft"),
        _rec("r-b5", "docB", 3, "p3-t2", 2, 1, "PA + 20 wt% CF", ["pa"],
             [{"material": "carbon-fiber", "fraction": "20 wt%"}],
             "thermal_conductivity", "0.90", 0.90, "W/(m*K)"),
        # 모순 쌍(고) — 같은 조성 epoxy + 30wt% BN, 정규화 20.0 (docA 1.0의 20배).
        _rec("r-b6", "docB", 4, "p4-t3", 1, 1, "epoxy + 30 wt% BN", ["epoxy"],
             [{"material": "boron-nitride", "fraction": "30 wt%"}],
             "thermal_conductivity", "20.0", 20.0, "W/(m*K)"),
    ]
    _write_doc(tmp_path, "docA", A,
               {"doc_id": "docA", "doc_type": "paper", "title": "GNP/PP",
                "year": 2025, "materials": ["pp", "graphene-nanoplatelets"],
                "topics": ["열전도"], "stats": {"n_tables": 4, "n_records": len(A)}})
    _write_doc(tmp_path, "docB", B,
               {"doc_id": "docB", "doc_type": "paper", "title": "CF/PA",
                "year": 2020, "materials": ["pa", "carbon-fiber"],
                "topics": ["기계물성"], "stats": {"n_tables": 3, "n_records": len(B)}})
    # 코퍼스만(파싱 전) 문서 하나 — 단계 분류 검증용.
    (tmp_path / "corpus" / "docC").mkdir(parents=True)
    # 결정적 레지스트리(confirmed 2 + draft 1) + 문서 로컬 델타 1 — 카운팅 검증용.
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "materials.yaml").write_text(yaml.safe_dump({"materials": [
        {"id": "pp", "name": "PP", "status": "confirmed"},
        {"id": "pa", "name": "PA", "status": "confirmed"},
        {"id": "new-filler", "name": "새필러", "status": "draft"},
    ]}, allow_unicode=True), encoding="utf-8")
    # 실물 normalize_materials 스키마: {doc_id, proposed:[new_canonical], raw_deltas:[전체]}.
    # apply_review 병합 추적과 동일 기준으로 병합대기를 센다:
    #   proposed 미merged(1) + synonym_of 미_applied·target_id 있음(2) = 3.
    #   (new_canonical raw_delta는 proposed와 중복이라 제외, _applied·merged·skip 제외)
    (tmp_path / "kb" / "docs" / "docA" / "registry_delta.yaml").write_text(
        yaml.safe_dump({
            "doc_id": "docA",
            "proposed": [
                {"id": "nickel-coated-carbon-fiber", "name": "NCCF",
                 "status": "draft"},                       # 미merged → +1
                {"id": "already-merged", "name": "AM", "status": "confirmed",
                 "merged": True},                           # merged → 제외
            ],
            "raw_deltas": [
                {"input_name": "NCCF", "action": "new_canonical",
                 "id": "nickel-coated-carbon-fiber", "target_id": None},  # proposed와 중복 → 제외
                {"input_name": "PAN_39.4", "action": "synonym_of", "id": None,
                 "target_id": "carbon-fiber"},              # +1
                {"input_name": "PAN_50.5", "action": "synonym_of", "id": None,
                 "target_id": "carbon-fiber"},              # +1
                {"input_name": "CC_49.5", "action": "synonym_of", "id": None,
                 "target_id": "carbon-fiber", "_applied": True},  # 적용됨 → 제외
                {"input_name": "temp_25C", "action": "skip", "id": None,
                 "target_id": None},                        # skip → 제외
            ],
        }, allow_unicode=True, sort_keys=False), encoding="utf-8")
    # metrics.jsonl 누적(실 호출 2 + dry_run 1).
    (tmp_path / "kb").mkdir(exist_ok=True)
    (tmp_path / "kb" / "metrics.jsonl").write_text(
        "\n".join([
            '{"ts":"t","task":"map_tables","doc_id":"docA","model":"sonnet",'
            '"input_tokens":26000,"output_tokens":200,"cost_usd":0.05,"retries":0,'
            '"ok":true,"dry_run":false}',
            '{"ts":"t","task":"make_card","doc_id":"docA","model":"sonnet",'
            '"input_tokens":2000,"output_tokens":150,"cost_usd":0.01,"retries":0,'
            '"ok":true,"dry_run":false}',
            '{"ts":"t","task":"map_tables","doc_id":"docB","model":"sonnet",'
            '"input_tokens":9999,"output_tokens":0,"cost_usd":0.0,"retries":0,'
            '"ok":true,"dry_run":true}',
        ]) + "\n", encoding="utf-8")
    return tmp_path, A, B


# --------------------------------------------------------------------------- #
# build_index
# --------------------------------------------------------------------------- #
def test_build_index_and_rebuild_idempotent(kb):
    root, A, B = kb
    s1 = bi.build_index(root)
    assert s1["n_records"] == len(A) + len(B)
    assert s1["n_docs"] == 2
    assert bi.index_path(root).exists()
    # 재빌드 멱등 — 통째 삭제 후 재생성해도 같은 수치.
    s2 = bi.build_index(root)
    assert s2 == s1


# --------------------------------------------------------------------------- #
# query_records
# --------------------------------------------------------------------------- #
def test_query_autobuilds_index(kb):
    root, *_ = kb
    assert not bi.index_path(root).exists()
    rows = run_query(root, property="thermal_conductivity")
    assert bi.index_path(root).exists()
    assert rows  # 자동 빌드 후 결과 반환


def test_numeric_filter_boundary(kb):
    root, *_ = kb
    rows = run_query(root, property="thermal_conductivity", max_value=1.0,
                     unit_normalized=True)
    vals = sorted(r["value_normalized"] for r in rows)
    # 1.0 경계 포함, 1.5/3.0/20.0 제외. secondary(0.50)·extra 제외.
    assert vals == [0.30, 0.42, 0.90, 1.0]
    assert all(v <= 1.0 for v in vals)
    ids = {r["record_id"] for r in rows}
    assert "r-a6" not in ids  # secondary 기본 제외
    # 각 행에 앵커·value_raw 존재(질의 스킬 인용용).
    for r in rows:
        assert r["value_raw"] and r["page"] and r["table_anchor"] and r["doc_id"]


def test_alias_resolves_to_canonical(kb):
    root, *_ = kb
    # 별칭 'k'가 thermal_conductivity로 resolve.
    rows = run_query(root, property="Young's modulus")
    assert {r["property"] for r in rows} == {"tensile_modulus"}


def test_secondary_excluded_by_default(kb):
    root, *_ = kb
    default = run_query(root, property="thermal_conductivity")
    assert all(not r["secondary"] for r in default)
    with_sec = run_query(root, property="thermal_conductivity",
                         include_secondary=True)
    assert any(r["record_id"] == "r-a6" for r in with_sec)
    assert len(with_sec) == len(default) + 1


def test_extra_excluded_by_default(kb):
    root, *_ = kb
    default = run_query(root)
    assert all(r["property"] != "xrd_alpha_ratio" for r in default)
    with_extra = run_query(root, include_extra=True)
    assert any(r["property"] == "xrd_alpha_ratio" for r in with_extra)


def test_status_and_material_filters(kb):
    root, *_ = kb
    conf = run_query(root, property="thermal_conductivity", status="confirmed")
    assert all(r["status"] == "confirmed" for r in conf)
    # material 필터는 matrix+filler 어디든 매칭.
    gnp = run_query(root, material="graphene-nanoplatelets")
    assert gnp and all("graphene-nanoplatelets" in r["fillers"] for r in gnp)


# --------------------------------------------------------------------------- #
# gap_report
# --------------------------------------------------------------------------- #
def test_contradiction_detected(kb):
    root, *_ = kb
    records = bi.load_all_records(root)
    contradictions = gr.find_contradictions(records, factor=10.0)
    assert len(contradictions) == 1
    c = contradictions[0]
    assert c["materials"] == ["epoxy"] and c["property"] == "thermal_conductivity"
    assert c["ratio"] == 20.0
    # 양쪽 앵커가 서로 다른 문서를 가리킨다.
    assert c["low"]["anchor"]["doc"] == "docA"
    assert c["high"]["anchor"]["doc"] == "docB"


def test_contradiction_factor_threshold(kb):
    root, *_ = kb
    records = bi.load_all_records(root)
    # 임계 ×25면 ×20 쌍은 잡히지 않는다.
    assert gr.find_contradictions(records, factor=25.0) == []


def test_coverage_and_gaps(kb):
    root, *_ = kb
    records = bi.load_all_records(root)
    core = list(gr.property_ids())
    cov = gr.coverage_matrix(records, core)
    # pp × thermal_conductivity: confirmed 존재(secondary 제외해도 a1~a3).
    assert cov["cell"][("pp", "thermal_conductivity")]["confirmed"] >= 3
    # pa 는 문서 1편이지만 emi_se 등 핵심 물성 다수 결측 → 갭 요약에 등장.
    gaps = gr.summarize_gaps(cov, core)
    pa_gap = next((g for g in gaps if g["material"] == "pa"), None)
    assert pa_gap and "emi_se" in pa_gap["missing_core_properties"]
    # 마크다운 생성이 예외 없이 되고 표/모순 섹션을 포함.
    md = gr.build_markdown(records, 10.0)
    assert "커버리지 매트릭스" in md and "모순 탐지" in md and "×20" in md


# --------------------------------------------------------------------------- #
# kb_status
# --------------------------------------------------------------------------- #
def test_status_totals_and_stages(kb):
    root, A, B = kb
    st = ks.status(root)
    stages = {d["doc_id"]: d["stage"] for d in st["docs"]}
    assert stages["docC"] == "corpus_only"     # 파싱 전
    assert stages["docA"] in ("draft", "review_pending")  # draft 레코드 있음
    t = st["record_totals"]
    assert t["n_records"] == len(A) + len(B)
    assert t["draft"] == 3      # a5, a7, b4
    assert t["confirmed"] == t["n_records"] - t["draft"]
    # metrics 누적은 dry_run 제외(호출 2, 입력 28000).
    assert st["metrics"]["calls"] == 2
    assert st["metrics"]["input_tokens"] == 28000
    assert round(st["metrics"]["cost_usd"], 4) == 0.06
    # 레지스트리 카운트(confirmed 2 · draft 1 · 병합대기 델타 3 — 실물 스키마 기준).
    assert st["registry"]["confirmed"] == 2
    assert st["registry"]["draft"] == 1
    assert st["registry"]["pending_deltas"] == 3
    # 렌더가 예외 없이.
    assert "지식베이스 상태" in ks.format_status(st)


# ── 컴팩트 출력 포맷 (회사 검증 B-3) ──────────────────────────────────
def test_table_format_shows_conditions(kb):
    """conditions가 컴팩트 표에 노출된다 — std_dev를 별개 측정치로 오인하지 않도록."""
    root, _A, _B = kb
    rows = run_query(root, property="thermal_conductivity")
    assert rows
    rows[0]["conditions"] = "std_dev"
    out = format_rows(rows, "table")
    assert "conditions" in out.splitlines()[2]
    assert "std_dev" in out
