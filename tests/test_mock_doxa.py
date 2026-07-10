"""mock_doxa가 진짜 doxa의 알려진 계약 차이·오염을 실제로 생성하는지(회귀 커버).

회사 실물 검증에서 드러난 A-1~A-5는 전부 실제 zip에서만 발현됐고 mock은 옛 가정대로만
생성하고 있었다. 이 테스트들이 없으면 어댑터·엔진의 대응 분기가 pytest에서 한 번도
실행되지 않는다(커버리지 0). PDF 없이 도는 순수 함수 단위로 고정한다.
"""

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ADAPTERS = REPO_ROOT / "adapters"


def _load(mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, ADAPTERS / f"{mod_name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


md_mod = _load("mock_doxa")


def _table(page_no: int = 2, grid=None) -> "md_mod.Element":
    grid = grid or [["Sample", "Strength"], ["PP", "32.5"]]
    return md_mod.Element(
        id=3, type="TABLE", bbox={"l": 50, "t": 100, "r": 300, "b": 200},
        content=md_mod.grid_to_html(grid), _grid=grid)


# ── A-1. 미디어 타입의 level은 null ──────────────────────────────────
def test_media_level_serialized_as_null():
    for etype in ("PICTURE", "CHART", "TABLE", "HEADER_IMAGE", "FOOTER_IMAGE"):
        el = md_mod.Element(id=1, type=etype, bbox={}, content="")
        assert el.to_json()["level"] is None, etype


def test_non_media_level_stays_int():
    el = md_mod.Element(id=1, type="SECTION_HEADER", bbox={}, content="X", level=2)
    assert el.to_json()["level"] == 2


# ── A-2. TABLE content 뒤 공백 + md 인라인 분기 ──────────────────────
def test_table_html_has_trailing_space():
    html = md_mod.grid_to_html([["a", "b"], ["1", "2"]])
    assert html.endswith("</table>  ")
    assert html.strip().startswith("<table><tbody>")


def test_md_table_inlines_icon_reference_only_when_nested():
    html = md_mod.grid_to_html([["a", "b"], ["1", "2"]])
    # 아이콘 없는 표: json content가 바이트 그대로(뒤 공백 포함) md에 들어간다.
    assert md_mod.table_html_for_md(html, None) == html
    # 아이콘 있는 표: 첫 데이터 셀 안에 그림참조가 끼어들어 json content와 달라진다.
    with_icon = md_mod.table_html_for_md(html, "2p__1.jpeg")
    assert "![](images/2p__1.jpeg)" in with_icon
    assert with_icon != html


# ── A-3. 중첩 셀 아이콘의 전역카운터 파일명(언더스코어2) ─────────────
def test_inject_cell_icons_uses_double_underscore_name():
    table = _table(page_no=2)
    page_map = {2: [table]}
    md_mod.inject_cell_icons(page_map)

    icons = [c for c in table.children if c.type == "PICTURE"]
    assert len(icons) == 1
    icon = icons[0]
    assert icon._img_name == "2p__1.jpeg"          # 언더스코어2, 로컬 id와 무관
    assert icon._img_name != f"2p_{icon.id}.jpeg"  # top-level 규칙이 아니다
    assert icon._clip is not None                  # 렌더 대상


def test_inject_cell_icons_only_even_pages():
    """홀수 페이지 표는 아이콘 없이 남아 '정확 일치' 검사 경로를 살려 둔다."""
    odd, even = _table(page_no=1), _table(page_no=2)
    md_mod.inject_cell_icons({1: [odd], 2: [even]})
    assert not odd.children
    assert len(even.children) == 1


def test_inject_cell_icons_is_idempotent():
    table = _table()
    md_mod.inject_cell_icons({2: [table]})
    md_mod.inject_cell_icons({2: [table]})
    assert len([c for c in table.children if c.type == "PICTURE"]) == 1


# ── A-4. 곱셈기호 대문자화 ───────────────────────────────────────────
def test_mult_sign_uppercases_between_digits():
    c = md_mod.Corruptor(enabled=True)
    assert c.mult_sign("6.8 × 105 S/m") == "6.8 X 105 S/m"
    assert c.mult_sign("1.2×104") == "1.2 X 104"


def test_mult_sign_disabled_in_clean_mode():
    assert md_mod.Corruptor(enabled=False).mult_sign("6.8 × 105") == "6.8 × 105"


def test_superscript_loss_then_mult_sign_yields_real_doxa_shape():
    """위첨자 소실 + 곱셈기호가 겹치면 실제 논문에서 본 '6.8 X 105'가 된다."""
    c = md_mod.Corruptor(enabled=True)
    assert c.mult_sign(c.superscript("6.8 × 10⁵")) == "6.8 X 105"


# ── A-5. 회전 표 셀 반전 ─────────────────────────────────────────────
def test_corrupt_rotated_table_reverses_reference_column():
    table = _table()
    n = md_mod.corrupt_rotated_table([[table]], md_mod.Corruptor(enabled=True))
    assert n == 2                                  # 헤더 + 데이터 1행
    assert "ecnerefeR" in table.content            # "Reference" 반전
    assert "]85[" in table.content                 # "[58]" 반전
    assert md_mod.REVERSED_BRACKET_RE.search(table.content)


def test_corrupt_rotated_table_preserves_value_cells():
    table = _table()
    md_mod.corrupt_rotated_table([[table]], md_mod.Corruptor(enabled=True))
    assert "<td>32.5</td>" in table.content


def test_corrupt_rotated_table_noop_in_clean_mode():
    table = _table()
    before = table.content
    assert md_mod.corrupt_rotated_table([[table]], md_mod.Corruptor(enabled=False)) == 0
    assert table.content == before


def test_corruption_log_counts_reversed_cells():
    table = _table()
    md_mod.corrupt_rotated_table([[table]], md_mod.Corruptor(enabled=True))
    js = {"pages": [{"layout": [table.to_json()]}]}
    log = md_mod.measure_corruption("", js, enabled=True)
    assert log["reversed_cells_json"] == 1   # "]85[" 한 건
