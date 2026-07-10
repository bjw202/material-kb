"""doxa_zip 왕복 검증.

집엔 진짜 doxa zip이 없으므로, 진짜 doxa 산출과 동형인 **오염 로그 없는** doxa 디렉토리를
합성해 zip으로 묶고 → doxa_zip으로 풀어 → verify_contract 계약검사를 통과하는지 왕복 확인한다.
평면 zip / 래핑 폴더 zip / 오염 무주입 / zip-slip 방어 / (있으면) 실물 mock 산출물 왕복.
"""

import importlib.util
import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
ADAPTERS = REPO_ROOT / "adapters"


def _load(mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, ADAPTERS / f"{mod_name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


doxa_zip = _load("doxa_zip")
verify_contract = _load("verify_contract")


# --------------------------------------------------------------------------- #
# 합성 doxa 픽스처 (진짜 doxa와 동형, 오염 로그 없음)
# --------------------------------------------------------------------------- #
# 진짜 doxa의 TABLE content는 </table> 뒤에 공백이 붙어 온다(회사 검증 A-2).
_TABLE_HTML = ("<table><tbody><tr><td>a</td><td>b</td></tr>"
               "<tr><td>1</td><td>2</td></tr></tbody></table>  ")
# md는 표 셀 안에 중첩 PICTURE의 그림참조를 끼워 넣어 raw json content와 달라진다(A-2).
_TABLE_HTML_IN_MD = ("<table><tbody><tr><td>a</td><td>b ![](images/2p__1.jpeg)</td></tr>"
                     "<tr><td>1</td><td>2</td></tr></tbody></table>")

_DOC = {
    "name": "synthetic_doc",
    "pages": [
        {"page_no": 1, "page_size": {"width": 595.0, "height": 842.0}, "layout": [
            {"id": 1, "type": "TITLE", "bbox": {"l": 50, "t": 40, "r": 500, "b": 60},
             "content": "Synthetic Title", "level": 0, "children": []},
            # 미디어 타입의 level은 진짜 doxa에서 항상 null(A-1).
            {"id": 2, "type": "PICTURE", "bbox": {"l": 50, "t": 100, "r": 300, "b": 300},
             "content": "", "level": None, "children": []},
            {"id": 3, "type": "CAPTION", "bbox": {"l": 50, "t": 305, "r": 300, "b": 320},
             "content": "Figure 1. A synthetic figure.", "level": 0, "children": []},
            # 진짜 doxa에 있는 타입도 섞어 verify ALLOWED_TYPES를 실전 검사.
            {"id": 4, "type": "HEADER_IMAGE", "bbox": {"l": 0, "t": 0, "r": 595, "b": 30},
             "content": "", "level": None, "children": []},
        ]},
        {"page_no": 2, "page_size": {"width": 595.0, "height": 842.0}, "layout": [
            {"id": 1, "type": "TEXT", "bbox": {"l": 50, "t": 40, "r": 500, "b": 80},
             "content": "Body text with a formula.", "level": 0, "children": []},
            {"id": 2, "type": "FORMULA_NUMBER", "bbox": {"l": 500, "t": 90, "r": 520, "b": 105},
             "content": "(1)", "level": 0, "children": []},
            # 표를 캡션의 child로 중첩 → verify의 재귀 표 카운트를 실제로 걷게 함(7/27 케이스).
            # 그 표는 다시 셀 아이콘 PICTURE를 child로 품는다(A-2/A-3) — 이 중첩 PICTURE의
            # 이미지 파일명은 전역카운터 {page}p__{n}.jpeg(언더스코어2)라 top-level 규칙과 다르다.
            {"id": 3, "type": "CAPTION", "bbox": {"l": 50, "t": 110, "r": 300, "b": 125},
             "content": "Table 1. A synthetic table.", "level": 0, "children": [
                 {"id": 4, "type": "TABLE", "bbox": {"l": 50, "t": 130, "r": 300, "b": 190},
                  "content": _TABLE_HTML, "level": None, "children": [
                      {"id": 5, "type": "PICTURE",
                       "bbox": {"l": 200, "t": 135, "r": 215, "b": 150},
                       "content": "", "level": None, "children": []},
                  ]},
             ]},
        ]},
    ],
    "errors": [], "groups": [], "texts": [], "pictures": [], "tables": [],
}

_MD = (
    "<!-- page-break:page-1 -->\n"
    "# Synthetic Title\n"
    "![1p_2.jpeg](images/1p_2.jpeg)\n"
    "Figure 1. A synthetic figure.\n"
    "<!-- page-break:page-2 -->\n"
    "Body text with a formula. (1)\n"
    "Table 1. A synthetic table.\n"
    f"{_TABLE_HTML_IN_MD}\n"
)

# 중첩 PICTURE의 전역카운터 파일명(언더스코어2). md 그림참조 정규식은 이걸 못 잡는다.
_NESTED_IMG = "2p__1.jpeg"


def _write_fixture(root: Path) -> Path:
    """오염 로그 없는(=진짜 doxa 동형) 합성 doxa 디렉토리를 root에 만든다."""
    (root / "markdown" / "images").mkdir(parents=True)
    (root / "page_image").mkdir(parents=True)
    (root / "output.json").write_text(json.dumps(_DOC, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    (root / "markdown" / "output.md").write_text(_MD, encoding="utf-8")
    (root / "markdown" / "images" / "1p_2.jpeg").write_bytes(b"\xff\xd8\xff\xd9")
    (root / "markdown" / "images" / _NESTED_IMG).write_bytes(b"\xff\xd8\xff\xd9")
    for n in (1, 2):
        (root / "page_image" / f"page_{n}.jpeg").write_bytes(b"\xff\xd8\xff\xd9")
    return root


def _zip_dir(src: Path, zip_path: Path, prefix: str = "") -> Path:
    """src 디렉토리를 zip으로. prefix가 있으면 래핑 폴더로 감싼다."""
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(src.rglob("*")):
            if p.is_file():
                arc = Path(prefix) / p.relative_to(src) if prefix else p.relative_to(src)
                zf.write(p, str(arc))
    return zip_path


# --------------------------------------------------------------------------- #
# 테스트
# --------------------------------------------------------------------------- #
def test_flat_zip_roundtrip(tmp_path):
    """래핑 폴더 없는 zip → doxa_zip → 계약 전건 통과."""
    src = _write_fixture(tmp_path / "src")
    zp = _zip_dir(src, tmp_path / "doc.zip")
    rep = doxa_zip.run(zp, tmp_path / "out")
    assert rep.ok(), rep.failures
    assert rep.checks > 0
    # 계약 루트가 최상위에 바로 나와야 함(래핑 폴더 없음).
    assert (tmp_path / "out" / "output.json").exists()
    assert (tmp_path / "out" / "markdown" / "output.md").exists()


def test_wrapped_zip_stripped(tmp_path):
    """단일 래핑 폴더가 붙은 zip → doxa_zip이 벗겨내고 계약 통과."""
    src = _write_fixture(tmp_path / "src")
    zp = _zip_dir(src, tmp_path / "wrapped.zip", prefix="somedoc_v2/")
    rep = doxa_zip.run(zp, tmp_path / "out")
    assert rep.ok(), rep.failures
    assert (tmp_path / "out" / "output.json").exists()
    # 래핑 폴더가 out 아래에 남아있으면 안 됨.
    assert not (tmp_path / "out" / "somedoc_v2").exists()


def test_no_corruption_injection(tmp_path):
    """doxa_zip은 콘텐츠를 손대지 않는다: md·json 바이트 동일, 오염 로그 미생성."""
    src = _write_fixture(tmp_path / "src")
    zp = _zip_dir(src, tmp_path / "doc.zip")
    doxa_zip.unpack(zp, tmp_path / "out")
    assert ((tmp_path / "out" / "output.json").read_bytes()
            == (src / "output.json").read_bytes())
    assert ((tmp_path / "out" / "markdown" / "output.md").read_bytes()
            == (src / "markdown" / "output.md").read_bytes())
    # 진짜 doxa엔 오염 로그가 없어야 하고, doxa_zip이 만들지도 않아야 함.
    assert not (tmp_path / "out" / "_mock_corruption_log.json").exists()


def test_allowed_types_cover_real_doxa():
    """verify가 진짜 doxa 14종 type을 전부 허용하는지(합성 픽스처에 HEADER_IMAGE·FORMULA_NUMBER 포함)."""
    required = {"TITLE", "SECTION_HEADER", "TEXT", "PICTURE", "CAPTION", "TABLE",
                "CHART", "HEADER_IMAGE", "PAGE_HEADER", "PAGE_FOOTER", "FOOTNOTE",
                "PAGENUMBER", "FORMULA_NUMBER", "FOOTER_IMAGE"}
    assert required <= verify_contract.ALLOWED_TYPES


def test_media_level_null_accepted(tmp_path):
    """A-1: PICTURE·TABLE·HEADER_IMAGE의 level이 null이어도 계약 통과.

    비미디어 타입의 level이 null이면 여전히 실패해야 한다(과완화 방지).
    """
    src = _write_fixture(tmp_path / "src")
    rep = verify_contract.verify(src)
    assert rep.ok(), rep.failures

    doc = json.loads((src / "output.json").read_text(encoding="utf-8"))
    doc["pages"][1]["layout"][0]["level"] = None  # TEXT — 미디어가 아니다
    (src / "output.json").write_text(json.dumps(doc), encoding="utf-8")
    rep = verify_contract.verify(src)
    assert not rep.ok()
    assert any("level" in f for f in rep.failures)


def test_table_content_trailing_space_and_nested_picture(tmp_path):
    """A-2: TABLE content 뒤 공백 + 중첩 PICTURE로 md와 정확일치하지 않아도 통과.

    단 raw html 형식(strip 후 <table><tbody>…</table>)은 여전히 강제한다.
    """
    src = _write_fixture(tmp_path / "src")
    doc = json.loads((src / "output.json").read_text(encoding="utf-8"))
    table = doc["pages"][1]["layout"][2]["children"][0]
    assert table["content"].endswith("  "), "픽스처가 뒤 공백을 잃었다"
    assert table["content"] not in (src / "markdown" / "output.md").read_text("utf-8")
    assert verify_contract.verify(src).ok()

    # raw html이 아니면(GFM 등) 실패해야 한다.
    table["content"] = "| a | b |\n| 1 | 2 |"
    (src / "output.json").write_text(json.dumps(doc), encoding="utf-8")
    rep = verify_contract.verify(src)
    assert not rep.ok()
    assert any("raw html" in f for f in rep.failures)


def test_nested_picture_exempt_from_toplevel_filename_rule(tmp_path):
    """A-3: TABLE에 중첩된 PICTURE는 {page}p_{id} 클립·md 그림참조 검사에서 제외."""
    src = _write_fixture(tmp_path / "src")
    # 중첩 PICTURE(p2 id=5)가 top-level 규칙 파일을 요구하면 안 된다.
    assert not (src / "markdown" / "images" / "2p_5.jpeg").exists()
    rep = verify_contract.verify(src)
    assert rep.ok(), rep.failures

    # top-level PICTURE의 클립이 없으면 여전히 실패한다(검사 자체는 살아 있음).
    (src / "markdown" / "images" / "1p_2.jpeg").unlink()
    rep = verify_contract.verify(src)
    assert not rep.ok()
    assert any("1p_2.jpeg" in f for f in rep.failures)


def test_zip_slip_rejected(tmp_path):
    """'..' 탈출 멤버가 있는 zip은 거부한다(zip-slip 방어)."""
    zp = tmp_path / "evil.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("output.json", "{}")
        zf.writestr("../evil.txt", "pwned")
    with pytest.raises(ValueError):
        doxa_zip.unpack(zp, tmp_path / "out")


def test_missing_contract_root_fails(tmp_path):
    """output.json이 없는 zip은 계약 루트 부재로 실패한다."""
    zp = tmp_path / "empty.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("readme.txt", "no contract here")
    with pytest.raises(FileNotFoundError):
        doxa_zip.unpack(zp, tmp_path / "out")


# --- 실물 mock 산출물 왕복(있을 때만) — 오염 로그를 떼어 진짜 doxa처럼 취급 ---
_REAL = REPO_ROOT / "data" / "doxa_out" / "04_Cu_Ni_coating_carbon_fiber_2019"


@pytest.mark.skipif(not _REAL.exists(), reason="실물 mock 산출물 없음(data/doxa_out/)")
def test_real_mock_output_roundtrip(tmp_path):
    """실물 규모(13p) mock 산출물을 진짜 doxa처럼(오염 로그 제거) 왕복 검증."""
    src = tmp_path / "src"
    shutil.copytree(_REAL, src)
    (src / "_mock_corruption_log.json").unlink(missing_ok=True)  # 진짜 doxa엔 없음
    zp = _zip_dir(src, tmp_path / "real.zip", prefix="04_Cu_Ni/")  # 래핑까지 겸사
    rep = doxa_zip.run(zp, tmp_path / "out")
    assert rep.ok(), rep.failures
    assert rep.checks > 100
