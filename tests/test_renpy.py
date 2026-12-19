from pathlib import Path

from kotobridge.engines.renpy import RenPyAdapter


def test_extracts_renpy_strings_and_exports_target_locale(tmp_path: Path):
    source = tmp_path / "game"
    strings = source / "game" / "tl" / "None"
    strings.mkdir(parents=True)
    (strings / "strings.rpy").write_text(
        'translate None strings:\n'
        '    old "Continue"\n'
        '    new ""\n'
        '    old "Quit"\n'
        '    new ""\n',
        encoding="utf-8",
    )
    adapter = RenPyAdapter()
    entries = adapter.extract(source)
    assert [entry.source for entry in entries] == ["Continue", "Quit"]
    entries[0].target = "続ける"
    output = tmp_path / "translated"
    adapter.export(source, output, entries, "JA")
    generated = output / "game" / "tl" / "japanese" / "kotobridge_strings.rpy"
    text = generated.read_text(encoding="utf-8")
    assert "translate japanese strings:" in text
    assert "new '続ける'" in text


def test_extracts_conditional_menu_choices(tmp_path: Path):
    source = tmp_path / "game"
    game_dir = source / "game"
    game_dir.mkdir(parents=True)
    (game_dir / "script.rpy").write_text(
        'label start:\n'
        '    menu:\n'
        '        "Go outside":\n'
        '            pass\n'
        '        "Stay inside" if has_key:\n'
        '            pass\n',
        encoding="utf-8",
    )

    entries = RenPyAdapter().extract(source)
    assert [entry.source for entry in entries] == ["Go outside", "Stay inside"]
    assert all(entry.context == "Menu choice" for entry in entries)


def test_renpy_export_preserves_utf8_bom(tmp_path: Path):
    source = tmp_path / "game"
    game_dir = source / "game"
    game_dir.mkdir(parents=True)
    script = game_dir / "script.rpy"
    script.write_bytes(b"\xef\xbb\xbf" + 'label start:\n    e "こんにちは"\n'.encode("utf-8"))

    adapter = RenPyAdapter()
    entries = adapter.extract(source)
    assert [entry.source for entry in entries] == ["こんにちは"]
    entries[0].target = "Hello"

    output = tmp_path / "translated"
    adapter.export(source, output, entries, "EN-US")
    translated = output / "game" / "script.rpy"
    raw = translated.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert b"e 'Hello'" in raw
