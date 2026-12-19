from pathlib import Path

from kotobridge.engines.kag import KagAdapter
from kotobridge.engines.tyrano import TyranoAdapter


def test_kag_extracts_visible_lines_but_not_commands_or_script_blocks(tmp_path: Path):
    scenario = tmp_path / "scenario"
    scenario.mkdir()
    script = scenario / "start.ks"
    script.write_text(
        '*start\n'
        '#Alice\n'
        '[bg storage="room.jpg"]こんにちは[r]今日はいい天気ですね。\n'
        '[playse storage="open.ogg"]\n'
        '; comment not dialogue\n'
        '[iscript]\n'
        'var not_dialogue = "hello";\n'
        '[endscript]\n',
        encoding="utf-8",
    )
    entries = KagAdapter().extract(tmp_path)
    assert len(entries) == 1
    assert "こんにちは" in entries[0].source
    assert '[bg storage="room.jpg"]' in entries[0].source
    assert "Alice" in entries[0].context


def test_kag_export_preserves_tags_and_original_files(tmp_path: Path):
    scenario = tmp_path / "scenario"
    scenario.mkdir()
    script = scenario / "start.ks"
    original_line = '[name text="Alice"]こんにちは[r]元気？[l]\n'
    script.write_text(original_line, encoding="utf-8")
    adapter = KagAdapter()
    entries = adapter.extract(tmp_path)
    entries[0].target = '[name text="Alice"]Hello[r]How are you?[l]'
    output = tmp_path.parent / f"{tmp_path.name}-translated"
    adapter.export(tmp_path, output, entries, "EN-US")
    assert (output / "scenario" / "start.ks").read_text(encoding="utf-8") == entries[0].target + "\n"
    assert script.read_text(encoding="utf-8") == original_line


def test_tyrano_detection_is_more_specific_than_generic_kag(tmp_path: Path):
    (tmp_path / "tyrano").mkdir()
    (tmp_path / "tyrano" / "tyrano.js").write_text("// marker")
    scenario = tmp_path / "data" / "scenario"
    scenario.mkdir(parents=True)
    (scenario / "start.ks").write_text("こんにちは", encoding="utf-8")
    assert TyranoAdapter.detect(tmp_path)
    assert not KagAdapter.detect(tmp_path)


def test_kag_export_patch_files_stages_only_changed_script_and_refuses_xp3(tmp_path: Path):
    scenario = tmp_path / "scenario"
    scenario.mkdir()
    script = scenario / "start.ks"
    original = '[name text="Alice"]こんにちは[r]元気？[l]\n'
    script.write_text(original, encoding="utf-8")
    (tmp_path / "bg.png").write_bytes(b"unchanged image")
    adapter = KagAdapter()
    entries = adapter.extract(tmp_path)
    entries[0].target = '[name text="Alice"]Hello[r]How are you?[l]'
    staging = tmp_path.parent / f"{tmp_path.name}-patch-stage"

    written = adapter.export_patch_files(tmp_path, staging, entries, "EN-US")

    assert written == ["scenario/start.ks"]
    assert (staging / written[0]).read_text(encoding="utf-8") == entries[0].target + "\n"
    assert not (staging / "bg.png").exists()
    assert script.read_text(encoding="utf-8") == original
