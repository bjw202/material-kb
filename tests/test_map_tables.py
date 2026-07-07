"""map_tables 번들 다이제스트 — 행지향 표의 전체 행 라벨 포함."""

from engine.map_tables import _table_digest


def _row_oriented_table(n_rows=9):
    grid = [["Property", "PP", "PP/CF"]]  # header
    for i in range(1, n_rows):
        grid.append([f"prop_{i}", str(i), str(i * 2)])
    return {"table_id": "p7-t4", "caption": "Table X", "n_rows": len(grid),
            "n_cols": 3, "grid": grid}


def test_digest_includes_all_row_labels():
    table = _row_oriented_table(9)
    d = _table_digest(table, sample_rows=3)
    # 표본은 2~3행뿐이지만 전체 행 라벨은 모두 포함(9행 → 라벨 9개).
    assert len(d["sample_rows"]) == 3
    assert len(d["all_row_labels"]) == 9
    assert d["all_row_labels"][0] == "Property"
    # 표본에 없는 뒷행 라벨(prop_8)도 all_row_labels에 있다.
    assert "prop_8" in d["all_row_labels"]


def test_digest_row_labels_first_column_only():
    table = _row_oriented_table(4)
    d = _table_digest(table)
    assert d["all_row_labels"] == ["Property", "prop_1", "prop_2", "prop_3"]
