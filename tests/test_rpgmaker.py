import json
from pathlib import Path

from kotobridge.engines.rpgmaker import RpgMakerAdapter


def test_extracts_database_and_event_text(tmp_path: Path):
    data = tmp_path / "www" / "data"
    data.mkdir(parents=True)
    (data / "System.json").write_text(json.dumps({
        "gameTitle": "旅の始まり", "currencyUnit": "Gold", "terms": {"basic": ["Level", "HP"]}
    }), encoding="utf-8")
    (data / "Items.json").write_text(json.dumps([None, {"name": "薬草", "description": "HPを少し回復する"}]), encoding="utf-8")
    (data / "Map001.json").write_text(json.dumps({
        "events": [None, {"pages": [{"list": [
            {"code": 401, "parameters": ["こんにちは" ]},
            {"code": 102, "parameters": [["はい", "いいえ"]]},
        ]}]}]
    }), encoding="utf-8")

    entries = RpgMakerAdapter().extract(tmp_path)
    sources = {entry.source for entry in entries}
    assert "旅の始まり" in sources
    assert "薬草" in sources
    assert "HPを少し回復する" in sources
    assert "こんにちは" in sources
    assert "はい" in sources


def test_export_creates_copy_and_preserves_source(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    system = {"gameTitle": "原作タイトル", "currencyUnit": "Gold", "terms": {}}
    (data / "System.json").write_text(json.dumps(system, ensure_ascii=False), encoding="utf-8")
    entries = RpgMakerAdapter().extract(tmp_path)
    entries[0].target = "Translated title"
    output = tmp_path.parent / f"{tmp_path.name}-translated"

    RpgMakerAdapter().export(tmp_path, output, entries, "EN-US")

    copied = json.loads((output / "data" / "System.json").read_text(encoding="utf-8"))
    original = json.loads((tmp_path / "data" / "System.json").read_text(encoding="utf-8"))
    assert copied["gameTitle"] == "Translated title"
    assert original["gameTitle"] == "原作タイトル"


def test_export_patch_files_writes_only_changed_json_and_rejects_stale_sources(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    system = {"gameTitle": "原作タイトル", "currencyUnit": "Gold", "terms": {}}
    (data / "System.json").write_text(json.dumps(system, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "background.png").write_bytes(b"unchanged image")
    adapter = RpgMakerAdapter()
    entries = adapter.extract(tmp_path)
    entries[0].target = "Translated title"
    staging = tmp_path.parent / f"{tmp_path.name}-patch-stage"

    written = adapter.export_patch_files(tmp_path, staging, entries, "EN-US")

    assert written == ["data/System.json"]
    assert json.loads((staging / "data" / "System.json").read_text(encoding="utf-8"))["gameTitle"] == "Translated title"
    assert not (staging / "background.png").exists()
    assert json.loads((data / "System.json").read_text(encoding="utf-8"))["gameTitle"] == "原作タイトル"

    stale = adapter.extract(tmp_path)
    stale[0].target = "Wrong version"
    (data / "System.json").write_text(json.dumps({"gameTitle": "Different title", "currencyUnit": "Gold", "terms": {}}), encoding="utf-8")
    failed_stage = tmp_path.parent / f"{tmp_path.name}-stale-stage"
    import pytest
    with pytest.raises(ValueError, match="changed since extraction"):
        adapter.export_patch_files(tmp_path, failed_stage, stale, "EN-US")
