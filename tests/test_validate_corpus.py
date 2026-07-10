"""등록 교차검증(_validate_corpus) — 합성 corpus로 항상 실행되는 회귀.

회사 실물 doxa 3건이 "표 셀 아이콘 PICTURE"(TABLE의 child) 때문에 등록 단계에서
이미지 누락으로 실패했다. 중첩 미디어의 파일명은 top-level과 규칙이 다르므로
({page}p__{n}.jpeg, 언더스코어2 전역카운터) 엔진은 파일명 규칙을 알아선 안 되고
md 그림참조가 실존하는지만 확인해야 한다(TROUBLESHOOTING §1 불변식 7).
"""

import json
from pathlib import Path

import pytest

import engine.ingest_parse as ip

_TABLE_HTML = ("<table><tbody><tr><td>a</td><td>b</td></tr>"
               "<tr><td>1</td><td>2</td></tr></tbody></table>  ")
_TABLE_HTML_IN_MD = ("<table><tbody><tr><td>a</td><td>b ![](images/1p__1.jpeg)</td></tr>"
                     "<tr><td>1</td><td>2</td></tr></tbody></table>")

_DOC = {
    "name": "synthetic",
    "pages": [
        {"page_no": 1, "page_size": {"width": 595.0, "height": 842.0}, "layout": [
            {"id": 1, "type": "TITLE", "bbox": {"l": 50, "t": 40, "r": 500, "b": 60},
             "content": "T", "level": 0, "children": []},
            {"id": 2, "type": "PICTURE", "bbox": {"l": 50, "t": 100, "r": 300, "b": 300},
             "content": "", "level": None, "children": []},
            # 표가 셀 아이콘 PICTURE를 child로 품는다 — 등록이 실패하면 안 된다.
            {"id": 3, "type": "TABLE", "bbox": {"l": 50, "t": 320, "r": 300, "b": 400},
             "content": _TABLE_HTML, "level": None, "children": [
                 {"id": 4, "type": "PICTURE",
                  "bbox": {"l": 200, "t": 325, "r": 215, "b": 340},
                  "content": "", "level": None, "children": []},
             ]},
        ]},
    ],
    "errors": [], "groups": [], "texts": [], "pictures": [], "tables": [],
}

_MD = ("<!-- page-break:page-1 -->\n"
       "# T\n"
       "![1p_2.jpeg](images/1p_2.jpeg)\n"
       f"{_TABLE_HTML_IN_MD}\n")


def _write_corpus(root: Path) -> Path:
    (root / "markdown" / "images").mkdir(parents=True)
    (root / "page_image").mkdir(parents=True)
    (root / "output.json").write_text(json.dumps(_DOC, ensure_ascii=False),
                                      encoding="utf-8")
    (root / "markdown" / "output.md").write_text(_MD, encoding="utf-8")
    for fn in ("1p_2.jpeg", "1p__1.jpeg"):
        (root / "markdown" / "images" / fn).write_bytes(b"\xff\xd8\xff\xd9")
    (root / "page_image" / "page_1.jpeg").write_bytes(b"\xff\xd8\xff\xd9")
    return root


def test_nested_picture_does_not_block_registration(tmp_path):
    """TABLE에 중첩된 PICTURE(전역카운터 파일명)가 있어도 등록 교차검증 통과."""
    src = _write_corpus(tmp_path / "src")
    assert ip._validate_corpus(src) == []
    # 중첩 PICTURE의 top-level 규칙 파일(1p_4.jpeg)은 존재하지 않는다 — 요구해서도 안 된다.
    assert not (src / "markdown" / "images" / "1p_4.jpeg").exists()


def test_registration_succeeds_end_to_end(tmp_path):
    """register_corpus가 중첩 미디어 corpus를 실제로 등록한다(exit 1 없이)."""
    src = _write_corpus(tmp_path / "src")
    corpus_dir = ip.register_corpus(src, "docX", repo_root=tmp_path / "repo")
    assert (corpus_dir / "output.json").exists()


def test_missing_referenced_image_still_fails(tmp_path):
    """md가 참조한 이미지가 실제로 없으면 등록은 여전히 실패하고 복사분을 남기지 않는다."""
    src = _write_corpus(tmp_path / "src")
    (src / "markdown" / "images" / "1p_2.jpeg").unlink()
    errors = ip._validate_corpus(src)
    assert any("1p_2.jpeg" in e for e in errors)

    repo = tmp_path / "repo"
    with pytest.raises(SystemExit) as e:
        ip.register_corpus(src, "docY", repo_root=repo)
    assert e.value.code == 1
    assert not (repo / "corpus" / "docY").exists()


def test_nested_cell_icon_missing_is_caught(tmp_path):
    """셀 안에서 참조된 중첩 이미지가 없으면 잡아낸다(면제가 아니라 규칙 불문 검사)."""
    src = _write_corpus(tmp_path / "src")
    (src / "markdown" / "images" / "1p__1.jpeg").unlink()
    errors = ip._validate_corpus(src)
    assert any("1p__1.jpeg" in e for e in errors)


def test_table_count_mismatch_still_caught(tmp_path):
    """표수 교차검증은 그대로 살아 있다."""
    src = _write_corpus(tmp_path / "src")
    (src / "markdown" / "output.md").write_text(_MD + _TABLE_HTML_IN_MD, encoding="utf-8")
    errors = ip._validate_corpus(src)
    assert any("표수 불일치" in e for e in errors)
