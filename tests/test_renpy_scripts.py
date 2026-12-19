import ast
from pathlib import Path

from kotobridge.engines.renpy import RenPyAdapter


def test_extracts_renpy_dialogue_menus_ui_and_skips_python(tmp_path: Path):
    game = tmp_path / "game"
    game.mkdir()
    script = game / "script.rpy"
    script.write_text(
        'define e = Character("Eileen")\n'
        'label start:\n'
        '    "今日はいい天気。"\n'
        '    e "おはよう、[player_name]！"\n'
        '    menu:\n'
        '        "行く":\n'
        '            pass\n'
        '    textbutton "設定" action ShowMenu("preferences")\n'
        '    $ greeting = "this is code"\n'
        '    python:\n'
        '        python_text = "not dialogue"\n',
        encoding="utf-8",
    )
    entries = RenPyAdapter().extract(tmp_path)
    sources = [entry.source for entry in entries]
    assert "今日はいい天気。" in sources
    assert "おはよう、[player_name]！" in sources
    assert "行く" in sources
    assert "設定" in sources
    assert "this is code" not in sources
    assert "not dialogue" not in sources


def test_renpy_script_export_only_changes_copy_and_preserves_syntax(tmp_path: Path):
    game = tmp_path / "game"
    game.mkdir()
    script = game / "script.rpy"
    original = 'label start:\n    e "こんにちは、[player_name]！"\n'
    script.write_text(original, encoding="utf-8")
    adapter = RenPyAdapter()
    entries = adapter.extract(tmp_path)
    assert len(entries) == 1
    entries[0].target = "Hello, [player_name]!"
    output = tmp_path.parent / f"{tmp_path.name}-translated"
    adapter.export(tmp_path, output, entries, "EN-US")
    exported = (output / "game" / "script.rpy").read_text(encoding="utf-8")
    assert "e 'Hello, [player_name]!'" in exported
    assert script.read_text(encoding="utf-8") == original
    assert "label start:" in exported


def test_renpy_export_patch_files_emits_script_delta_and_translation_table(tmp_path: Path):
    game = tmp_path / "game"
    game.mkdir()
    script = game / "script.rpy"
    source = 'label start:\n    e "こんにちは、[player_name]！"\n'
    script.write_bytes(b"\xef\xbb\xbf" + source.encode("utf-8"))
    adapter = RenPyAdapter()
    entries = adapter.extract(tmp_path)
    entries[0].target = "Hello, [player_name]!"
    staging = tmp_path.parent / f"{tmp_path.name}-patch-stage"

    written = adapter.export_patch_files(tmp_path, staging, entries, "EN-US")

    assert written == ["game/script.rpy"]
    assert (staging / "game" / "script.rpy").read_bytes().startswith(b"\xef\xbb\xbf")
    assert "Hello, [player_name]!" in (staging / "game" / "script.rpy").read_text(encoding="utf-8-sig")
    assert script.read_bytes() == b"\xef\xbb\xbf" + source.encode("utf-8")
