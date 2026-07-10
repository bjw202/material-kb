"""오케스트레이터 통합 — 합성 corpus + 가짜 게이트웨이(실 LLM 없이)."""

import json
from pathlib import Path

import pytest

from engine import ingest as ingest_mod
from engine.ingest import ingest_document
from engine.llm_gateway import LLMGateway


def _make_corpus(tmp: Path) -> Path:
    corpus = tmp / "corpus" / "demo"
    (corpus / "markdown" / "images").mkdir(parents=True)
    (corpus / "page_image").mkdir(parents=True)
    html = ("<table><tbody>"
            "<tr><td>Sample</td><td>Tensile strength</td></tr>"
            "<tr><td>PP</td><td>32.5</td></tr>"
            "<tr><td>PP + 20 wt% carbon fiber</td><td>68.1 ± 2.0</td></tr>"
            "</tbody></table>")
    doc = {
        "name": "demo",
        "pages": [{
            "page_no": 1,
            "page_size": {"width": 595, "height": 842},
            "layout": [
                {"id": 1, "type": "TITLE", "bbox": {}, "content": "Demo Paper 2025",
                 "level": 0, "children": []},
                {"id": 2, "type": "CAPTION", "bbox": {},
                 "content": "Table 1. Mechanical properties.", "level": 0,
                 "children": [
                     {"id": 3, "type": "TABLE", "bbox": {}, "content": html,
                      "level": 0, "children": []}]},
            ],
        }],
        "errors": [], "groups": [], "texts": [], "pictures": [], "tables": [],
    }
    (corpus / "output.json").write_text(json.dumps(doc), encoding="utf-8")
    (corpus / "markdown" / "output.md").write_text(
        f"<!-- page-break:page-1 -->\n# Demo Paper 2025\nTable 1.\n{html}\n",
        encoding="utf-8")
    (corpus / "page_image" / "page_1.jpeg").write_bytes(b"\xff\xd8\xff")
    return corpus


def _outer(result_obj: dict) -> str:
    return json.dumps({
        "result": json.dumps(result_obj),
        "total_cost_usd": 0.05,
        "usage": {"input_tokens": 26000, "output_tokens": 120,
                  "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
    })


def _fake_runner(args):
    """프롬프트 내용으로 어떤 LLM 단계인지 판별해 캔드 응답을 돌려준다."""
    prompt = args[2]
    if "orientation" in prompt:  # map_tables
        return _outer({"tables": [{
            "table_id": "p1-t3",
            "orientation": "properties_in_columns",
            "header_row": 0, "label_col": 0,
            "columns": [
                {"index": 0, "role": "sample_label"},
                {"index": 1, "role": "property",
                 "property": "tensile_strength", "unit": "MPa"}],
            "confidence": "high"}]})
    if "topics" in prompt:  # make_card
        return _outer({"topics": ["기계물성"], "materials": ["PP", "CF"],
                       "key_claims": [{"claim": "CF가 인장강도를 높인다",
                                       "anchor": {"page": 1, "table": "p1-t3"}}]})
    if "미매칭" in prompt:  # normalize_materials
        return _outer({"deltas": []})
    raise AssertionError("예상치 못한 프롬프트")


def test_ingest_end_to_end(tmp_path, monkeypatch):
    corpus = _make_corpus(tmp_path)
    monkeypatch.setattr(ingest_mod, "REPO_ROOT", tmp_path)
    # 게이트웨이 metrics도 tmp로.
    gw = LLMGateway(runner=_fake_runner, repo_root=tmp_path)

    result = ingest_document(corpus, "demo", gw, model="haiku", year=2025)

    assert result["parse"]["tables"] == 1
    assert result["records"]["total"] == 2       # 2 샘플 × 1 물성
    # PP는 confirmed+high → auto, CF 섞인 샘플은 그대로 confirmed(둘 다 confirmed 재료)
    assert result["records"]["auto_confirmed"] >= 1

    doc_dir = tmp_path / "kb" / "docs" / "demo"
    import yaml
    recs = yaml.safe_load((doc_dir / "records.yaml").read_text(encoding="utf-8"))["records"]
    assert len(recs) == 2
    assert (doc_dir / "card.yaml").exists()
    card = yaml.safe_load((doc_dir / "card.yaml").read_text(encoding="utf-8"))
    assert card["year"] == 2025
    assert "기계물성" in card["topics"]
    # metrics: map + card = 2 호출 (normalize 0회, 미매칭 없음)
    assert result["llm"]["calls"] == 2


def test_index_refreshed_after_ingest(tmp_path, monkeypatch):
    """B-2: 인제스트 직후 질의하면 새 문서가 보인다(낡은 인덱스가 남지 않는다).

    이전엔 인덱스가 "파일 없을 때만" 빌드돼, 기존 인덱스가 있으면 방금 넣은 문서가
    "0건"으로 조용히 빠졌다.
    """
    from engine.query_records import run_query

    corpus = _make_corpus(tmp_path)
    monkeypatch.setattr(ingest_mod, "REPO_ROOT", tmp_path)

    # 인제스트 전에 (빈) 인덱스를 만들어 둔다 — 낡은 인덱스가 있는 상황 재현.
    from engine.build_index import build_index, index_path
    build_index(tmp_path)
    assert index_path(tmp_path).exists()
    assert run_query(tmp_path, property="tensile_strength") == []

    gw = LLMGateway(runner=_fake_runner, repo_root=tmp_path)
    ingest_document(corpus, "demo", gw, model="haiku", year=2025)

    rows = run_query(tmp_path, property="tensile_strength")
    assert [r["doc_id"] for r in rows] == ["demo", "demo"]


def test_reexpand_refreshes_index(tmp_path, monkeypatch):
    """재전개도 records.yaml을 다시 쓰므로 인덱스를 갱신해야 한다."""
    from engine.build_index import index_path
    from engine.query_records import run_query

    corpus = _make_corpus(tmp_path)
    monkeypatch.setattr(ingest_mod, "REPO_ROOT", tmp_path)
    gw = LLMGateway(runner=_fake_runner, repo_root=tmp_path)
    ingest_document(corpus, "demo", gw, model="haiku", year=2025)

    index_path(tmp_path).unlink()
    ingest_mod.reexpand_document("demo")
    assert index_path(tmp_path).exists()
    assert len(run_query(tmp_path, property="tensile_strength")) == 2


def test_ingest_dry_run(tmp_path):
    corpus = _make_corpus(tmp_path)
    import engine.ingest as im
    im.REPO_ROOT = tmp_path  # 산출 경로 격리
    gw = LLMGateway(runner=_fake_runner, repo_root=tmp_path, dry_run=True)
    result = ingest_document(corpus, "demo2", gw, model="haiku", dry_run=True)
    assert result["dry_run"] is True
    assert result["estimated_input_tokens"] > 0
    assert result["planned_llm_calls"] >= 2
