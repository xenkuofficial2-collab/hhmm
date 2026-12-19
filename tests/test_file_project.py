import csv
import json
from pathlib import Path

from kotobridge.file_formats import export_strings_file, scan_strings_file


def test_csv_round_trip(tmp_path: Path):
    source = tmp_path / "strings.csv"
    source.write_text("id,source,context\n1,こんにちは,greeting\n2,さようなら,bye\n", encoding="utf-8")
    file_format, entries = scan_strings_file(source)
    assert file_format == "file-csv"
    assert len(entries) == 2
    entries[0].target = "Hello"
    out = tmp_path / "out"
    target_file = export_strings_file(source, out, entries, file_format)
    with target_file.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["translation"] == "Hello"
    assert rows[1]["translation"] == ""


def test_json_round_trip(tmp_path: Path):
    source = tmp_path / "strings.json"
    source.write_text(json.dumps({"strings": [{"source": "こんにちは", "context": "greeting"}]}), encoding="utf-8")
    file_format, entries = scan_strings_file(source)
    entries[0].target = "Hello"
    target_file = export_strings_file(source, tmp_path / "out", entries, file_format)
    output = json.loads(target_file.read_text(encoding="utf-8"))
    assert output["strings"][0]["translation"] == "Hello"


def test_json_top_level_record_list_round_trip(tmp_path: Path):
    source = tmp_path / "strings.json"
    source.write_text(json.dumps([{"source": "おはよう"}]), encoding="utf-8")
    file_format, entries = scan_strings_file(source)
    entries[0].target = "Good morning"
    target_file = export_strings_file(source, tmp_path / "out", entries, file_format)
    output = json.loads(target_file.read_text(encoding="utf-8"))
    assert output[0]["translation"] == "Good morning"


def test_json_key_value_map_round_trip(tmp_path: Path):
    source = tmp_path / "strings.json"
    source.write_text(json.dumps({"title": "冒険", "menu": "開始"}), encoding="utf-8")
    file_format, entries = scan_strings_file(source)
    assert len(entries) == 2
    entries[0].target = "Adventure"
    target_file = export_strings_file(source, tmp_path / "out", entries, file_format)
    output = json.loads(target_file.read_text(encoding="utf-8"))
    assert output["title"] == "Adventure"
    assert output["menu"] == "開始"


def test_json_plain_string_array_round_trip(tmp_path: Path):
    source = tmp_path / "strings.json"
    source.write_text(json.dumps(["はじめる", "やめる"]), encoding="utf-8")
    file_format, entries = scan_strings_file(source)
    entries[1].target = "Quit"
    target_file = export_strings_file(source, tmp_path / "out", entries, file_format)
    output = json.loads(target_file.read_text(encoding="utf-8"))
    assert output == ["はじめる", "Quit"]
