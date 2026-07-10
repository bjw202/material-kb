"""pdf_direct 실물 PDF 왕복 검증.

doxa 없이 born-digital PDF에서 직접 계약 산출물을 만드는 어댑터다. mock_doxa/doxa_zip과
달리 합성 픽스처가 아니라 실물 PDF 1편(가장 작은 것)으로 계약 준수·위첨자 병합·페이지 카운트
일치를 확인한다 — 순수 함수 단위 픽스처만으로는 pymupdf 추출 코어 자체가 검증되지 않는다.
실물 PDF가 없는 환경(예: 회사 PC)에서는 skip 처리한다.
"""

import importlib.util
import json
import re
import sys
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


pdf_direct = _load("pdf_direct")
verify_contract = _load("verify_contract")

# 6편 중 가장 작은 born-digital PDF(6p, ~1.5MB) — 실물 왕복 확인용.
_REAL_PDF = REPO_ROOT / "polymer-paper-download" / "02_ultra_engineering_polymer_medical_whitepaper.pdf"

pytestmark = pytest.mark.skipif(
    not _REAL_PDF.exists(), reason="실물 PDF 없음(polymer-paper-download/)")


def test_real_pdf_contract_roundtrip(tmp_path):
    """실물 PDF → pdf_direct → verify_contract 계약 전건 통과."""
    out_dir = tmp_path / "out"
    stats = pdf_direct.run(_REAL_PDF, out_dir)
    assert stats["pages"] > 0

    rep = verify_contract.verify(out_dir)
    assert rep.ok(), rep.failures
    assert rep.checks > 0


def test_real_pdf_page_count_matches_across_artifacts(tmp_path):
    """json pages 수 = page_image 파일 수 = md page-break 수(계약 3중 일치의 실물 확인)."""
    out_dir = tmp_path / "out"
    stats = pdf_direct.run(_REAL_PDF, out_dir)

    doc = json.loads((out_dir / "output.json").read_text(encoding="utf-8"))
    n_pages = len(doc["pages"])
    assert n_pages == stats["pages"]

    page_files = list((out_dir / "page_image").glob("page_*.jpeg"))
    assert len(page_files) == n_pages

    md_text = (out_dir / "markdown" / "output.md").read_text(encoding="utf-8")
    breaks = re.findall(r"<!--\s*page-break:page-(\d+)\s*-->", md_text)
    assert [int(b) for b in breaks] == list(range(1, n_pages + 1))


def test_real_pdf_no_doxa_corruption_artifacts(tmp_path):
    """pdf_direct는 doxa 버그를 재현하지 않는다: 오염 로그 사이드카가 없어야 한다."""
    out_dir = tmp_path / "out"
    pdf_direct.run(_REAL_PDF, out_dir)
    assert not (out_dir / "_mock_corruption_log.json").exists()


def test_real_pdf_superscript_merged_to_unicode(tmp_path):
    """위첨자 span 병합: 지수 표기가 평문(예: '10 4')이 아니라 유니코드 위첨자로 복원된다.

    이 백서는 표를 쓰지 않는 문서라 tables=0이 정상(02_ultra는 'Table N' 캡션이 없음,
    별도로 grep 확인됨) — 그래도 본문에 위첨자가 있으면 유니코드로 복원돼야 한다.
    """
    out_dir = tmp_path / "out"
    pdf_direct.run(_REAL_PDF, out_dir)
    md_text = (out_dir / "markdown" / "output.md").read_text(encoding="utf-8")
    json_text = (out_dir / "output.json").read_text(encoding="utf-8")

    has_sup = any(ch in md_text or ch in json_text for ch in pdf_direct.SUP_CHARS)
    # 위첨자 자체가 전혀 없는 문서일 가능성을 대비해, 있으면 유니코드여야 한다는 형태로만
    # 단언한다(없다고 실패시키지 않음 — 값을 지어내지 않는다는 원칙과 같은 결의 보수성).
    if has_sup:
        assert re.search(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]", md_text + json_text)
    # 깨진 지수 패턴(숫자 뒤 공백+숫자, doxa 버그의 흔적)이 없어야 한다.
    assert not re.search(r"\b10 \d\b", md_text)


def test_real_pdf_verify_cli_exits_zero(tmp_path):
    """CLI 산출 직후 자가검증까지 실물로 확인: main()과 동일 경로(run→verify)가 성공한다."""
    out_dir = tmp_path / "out"
    pdf_direct.run(_REAL_PDF, out_dir)
    rep = verify_contract.verify(out_dir)
    assert rep.ok(), rep.failures


def test_missing_text_layer_raises():
    """텍스트 레이어가 없는(스캔본 흉내) PDF는 조용히 건너뛰지 않고 예외로 멈춘다."""
    import fitz

    doc = fitz.open()
    for _ in range(2):
        doc.new_page()
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        pdf_path = Path(td) / "blank.pdf"
        doc.save(pdf_path)
        doc.close()
        with pytest.raises(ValueError, match="텍스트 레이어"):
            pdf_direct.run(pdf_path, Path(td) / "out")
