"""ingest_parse a·b단계 — 실물 doxa 예시(12·04)를 임시 corpus로 인제스트해 검증."""

import json
import re
from pathlib import Path

import pytest

import engine.ingest_parse as ip

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA = REPO_ROOT / "data" / "doxa_out"
EX12 = DATA / "12_graphene_nanoplatelets_pp_composites"
EX04 = DATA / "04_Cu_Ni_coating_carbon_fiber_2019"

pytestmark = pytest.mark.skipif(
    not EX12.exists() or not EX04.exists(),
    reason="실물 doxa 예시가 없음(data/doxa_out/)")


def _json_table_anchors(src: Path) -> list[str]:
    """output.json을 children 재귀 포함 순회한 TABLE 앵커 목록(ground truth)."""
    doc = json.loads((src / "output.json").read_text(encoding="utf-8"))
    anchors = []

    def walk(els, pno):
        for e in els:
            if e.get("type") == "TABLE":
                anchors.append(f"p{pno}-t{e['id']}")
            walk(e.get("children") or [], pno)

    for p in doc["pages"]:
        walk(p["layout"], p["page_no"])
    return anchors


@pytest.fixture
def ingested12(tmp_path):
    res = ip.run_ingest(EX12, "doc12", repo_root=tmp_path, year=2025,
                        ts="2026-07-07T00:00:00")
    return tmp_path, res


def test_corpus_immutable_on_rerun(tmp_path):
    ip.run_ingest(EX12, "doc12", repo_root=tmp_path, year=2025)
    # corpus/doc12 가 이미 있으므로 재실행은 exit 1(불변 구역 보호).
    with pytest.raises(SystemExit) as e:
        ip.run_ingest(EX12, "doc12", repo_root=tmp_path, year=2025)
    assert e.value.code == 1
    # 기존 corpus 는 그대로 남아 있어야 한다.
    assert (tmp_path / "corpus" / "doc12" / "output.json").exists()


def test_cross_validation_pass(ingested12):
    _, res = ingested12
    assert res["cross_validation"] == "pass"
    assert res["pages"] == 15
    assert res["tables"] == 5


def test_text_md_clean_and_anchored(ingested12):
    tmp_path, _ = ingested12
    text = (tmp_path / "kb" / "docs" / "doc12" / "text.md").read_text(encoding="utf-8")
    # 페이지 앵커 15개(json 페이지 수와 일치).
    assert len(re.findall(r"<!-- page:\d+ -->", text)) == 15
    # json 소스 증명: md 파생 오염(\- 이스케이프, 문장중 <br />)이 없어야 한다.
    assert "\\-" not in text
    assert "<br />" not in text and "<br/>" not in text
    # 캡션 자간 정규화(캡션 첫 단어 한정 — 본문 프로세의 그림 참조 자간은 원문 보존).
    assert "Table 1." in text
    assert "T A B L E" not in text
    # 표/그림 캡션 줄은 첫 단어가 정규화된 표기(*Table.../*Figure...)로 시작한다.
    cap_lines = [l for l in text.splitlines()
                 if re.match(r"\*(Table|Figure|Scheme)\b", l)]
    assert len(cap_lines) == 15


def test_tables_written_with_contract_fields(ingested12):
    tmp_path, res = ingested12
    src = EX12
    tdir = tmp_path / "kb" / "docs" / "doc12" / "tables"
    files = sorted(p.name for p in tdir.glob("*.json"))
    assert len(files) == 5
    assert res["table_anchors"] == _json_table_anchors(src)

    # output.json 의 TABLE content(원문) 수집.
    doc = json.loads((src / "output.json").read_text(encoding="utf-8"))
    raw_by_anchor = {}

    def walk(els, pno):
        for e in els:
            if e.get("type") == "TABLE":
                raw_by_anchor[f"p{pno}-t{e['id']}"] = e["content"]
            walk(e.get("children") or [], pno)

    for p in doc["pages"]:
        walk(p["layout"], p["page_no"])

    for anchor, raw in raw_by_anchor.items():
        obj = json.loads((tdir / f"{anchor}.json").read_text(encoding="utf-8"))
        # html_raw 바이트 동일(원문 불변).
        assert obj["html_raw"] == raw
        assert obj["anchor"] == anchor and obj["table_id"] == anchor
        # grid 직사각형.
        widths = {len(r) for r in obj["grid"]}
        assert len(widths) <= 1
        # 계약 키 존재.
        for key in ("spans", "caption_matched_by", "footnote_candidates",
                    "layout_id", "page"):
            assert key in obj


def test_caption_matched_to_composition_table(ingested12):
    tmp_path, _ = ingested12
    # p4-t5 = 조성표(캡션이 부모 CAPTION으로 중첩된 케이스).
    obj = json.loads(
        (tmp_path / "kb" / "docs" / "doc12" / "tables" / "p4-t5.json"
         ).read_text(encoding="utf-8"))
    assert obj["caption_matched_by"] == "bbox_proximity"
    assert obj["caption"].startswith("Table 1.")


def test_card_skeleton_mechanical_only(ingested12):
    tmp_path, _ = ingested12
    import yaml
    card = yaml.safe_load(
        (tmp_path / "kb" / "docs" / "doc12" / "card.yaml").read_text(encoding="utf-8"))
    assert card["doc_id"] == "doc12"
    assert card["pages"] == 15 and card["table_count"] == 5 and card["figure_count"] == 9
    assert card["year"] == 2025 and card["status"] == "draft"
    assert card["ingested_at"] == "2026-07-07T00:00:00"
    assert card["authors_raw"] and "Satoh" in card["authors_raw"]
    # 판단 필드는 LLM 단계 소관 — 뼈대에 없어야 한다.
    for k in ("topics", "key_claims", "materials"):
        assert k not in card


def test_doc04_smoke_children_recursion(tmp_path):
    res = ip.run_ingest(EX04, "doc04", repo_root=tmp_path, year=2019)
    assert res["tables"] == 2
    # 파싱된 표 앵커가 json 재귀 순회 ground truth와 정확히 일치(중첩 누락 없음).
    tdir = tmp_path / "kb" / "docs" / "doc04" / "tables"
    parsed = sorted(p.stem for p in tdir.glob("*.json"))
    assert parsed == sorted(_json_table_anchors(EX04))
    # 페이지 앵커 == 페이지 수.
    text = (tmp_path / "kb" / "docs" / "doc04" / "text.md").read_text(encoding="utf-8")
    assert len(re.findall(r"<!-- page:\d+ -->", text)) == 13
