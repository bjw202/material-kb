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
_TABLE_HTML = ("<table><tbody><tr><td>a</td><td>b</td></tr>"
               "<tr><td>1</td><td>2</td></tr></tbody></table>")

_DOC = {
    "name": "synthetic_doc",
    "pages": [
        {"page_no": 1, "page_size": {"width": 595.0, "height": 842.0}, "layout": [
            {"id": 1, "type": "TITLE", "bbox": {"l": 50, "t": 40, "r": 500, "b": 60},
             "content": "Synthetic Title", "level": 0, "children": []},
            {"id": 2, "type": "PICTURE", "bbox": {"l": 50, "t": 100, "r": 300, "b": 300},
             "content": "", "level": 0, "children": []},
            {"id": 3, "type": "CAPTION", "bbox": {"l": 50, "t": 305, "r": 300, "b": 320},
             "content": "Figure 1. A synthetic figure.", "level": 0, "children": []},
            # 진짜 doxa에 있는 타입도 섞어 verify ALLOWED_TYPES를 실전 검사.
            {"id": 4, "type": "HEADER_IMAGE", "bbox": {"l": 0, "t": 0, "r": 595, "b": 30},
             "content": "", "level": 0, "children": []},
        ]},
        {"page_no": 2, "page_size": {"width": 595.0, "height": 842.0}, "layout": [
            {"id": 1, "type": "TEXT", "bbox": {"l": 50, "t": 40, "r": 500, "b": 80},
             "content": "Body text with a formula.", "level": 0, "children": []},
            {"id": 2, "type": "FORMULA_NUMBER", "bbox": {"l": 500, "t": 90, "r": 520, "b": 105},
             "content": "(1)", "level": 0, "children": []},
            # 표를 캡션의 child로 중첩 → verify의 재귀 표 카운트를 실제로 걷게 함(7/27 케이스).
            {"id": 3, "type": "CAPTION", "bbox": {"l": 50, "t": 110, "r": 300, "b": 125},
             "content": "Table 1. A synthetic table.", "level": 0, "children": [
                 {"id": 4, "type": "TABLE", "bbox": {"l": 50, "t": 130, "r": 300, "b": 190},
                  "content": _TABLE_HTML, "level": 0, "children": []},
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
    f"{_TABLE_HTML}\n"
)


def _write_fixture(root: Path) -> Path:
    """오염 로그 없는(=진짜 doxa 동형) 합성 doxa 디렉토리를 root에 만든다."""
    (root / "markdown" / "images").mkdir(parents=True)
    (root / "page_image").mkdir(parents=True)
    (root / "output.json").write_text(json.dumps(_DOC, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    (root / "markdown" / "output.md").write_text(_MD, encoding="utf-8")
    (root / "markdown" / "images" / "1p_2.jpeg").write_bytes(b"\xff\xd8\xff\xd9")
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
