"""engine/merge_registry.py — 델타 병합(임시 파일에만, 실 config 불변)."""

import yaml

from engine.merge_registry import merge_deltas


def _seed(tmp_path):
    path = tmp_path / "materials.yaml"
    path.write_text(yaml.safe_dump({"materials": [
        {"id": "peek", "name": "PEEK", "synonyms": ["polyetheretherketone"],
         "class": "polymer", "status": "confirmed"}]}, allow_unicode=True),
        encoding="utf-8")
    return path


def test_append_new(tmp_path):
    path = _seed(tmp_path)
    result = merge_deltas([{"id": "pekk", "name": "PEKK", "synonyms": [],
                            "class": "polymer"}], path)
    assert result["added"] == ["pekk"]
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert any(m["id"] == "pekk" and m["status"] == "confirmed"
               for m in data["materials"])


def test_skip_existing_id(tmp_path):
    path = _seed(tmp_path)
    result = merge_deltas([{"id": "peek", "name": "PEEK dup", "class": "polymer"}], path)
    assert result["added"] == []
    assert result["skipped"][0]["reason"] == "id_exists"


def test_skip_name_collision(tmp_path):
    path = _seed(tmp_path)
    # 다른 id지만 기존 synonym과 이름이 충돌.
    result = merge_deltas([{"id": "peek2", "name": "polyetheretherketone",
                            "class": "polymer"}], path)
    assert result["added"] == []
    assert result["skipped"][0]["reason"] == "name_collision"
