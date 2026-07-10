"""parse_table_html 병합 헤더(colspan/rowspan) 직사각형화 — 합성 픽스처.

pdf_direct가 만드는 표엔 span이 없어(doxa 시절 실물 표에서도 마찬가지였음) 이 케이스는
합성 HTML로만 검증된다(span 있는 표를 주는 다른 파서 산출물엔 있을 수 있음).
직사각형화된 grid의 각 셀 인덱스가 시각적 위치와 일치하고, 원 span이 spans로 기록되는지 확인.
"""

from engine.ingest_parse import parse_table_html

# 병합 헤더: Sample(rowspan 2) | Tensile(colspan 2) / Strength | Modulus / 데이터행
MERGED = (
    "<table><tbody>"
    "<tr><td rowspan=\"2\">Sample</td><td colspan=\"2\">Tensile</td></tr>"
    "<tr><td>Strength</td><td>Modulus</td></tr>"
    "<tr><td>PP</td><td>32.5</td><td>1.2</td></tr>"
    "</tbody></table>"
)


def test_rectangularized_grid():
    grid, spans = parse_table_html(MERGED)
    # 모든 행이 3열로 직사각형.
    assert [len(r) for r in grid] == [3, 3, 3]
    # colspan 값 복제(Tensile가 두 열에), rowspan 값 복제(Sample가 두 행에).
    assert grid[0] == ["Sample", "Tensile", "Tensile"]
    assert grid[1] == ["Sample", "Strength", "Modulus"]
    assert grid[2] == ["PP", "32.5", "1.2"]


def test_spans_recorded():
    _grid, spans = parse_table_html(MERGED)
    # 원 span>1 셀 2개가 원본 좌표로 기록.
    by_pos = {(s["row"], s["col"]): s for s in spans}
    assert by_pos[(0, 0)]["rowspan"] == 2 and by_pos[(0, 0)]["colspan"] == 1
    assert by_pos[(0, 1)]["colspan"] == 2 and by_pos[(0, 1)]["rowspan"] == 1


def test_no_spans_when_plain():
    plain = ("<table><tbody><tr><td>a</td><td>b</td></tr>"
             "<tr><td>1</td><td>2</td></tr></tbody></table>")
    grid, spans = parse_table_html(plain)
    assert grid == [["a", "b"], ["1", "2"]] and spans == []
