import struct
import sys
from pathlib import Path

import pytest

from kotobridge.engines import pe_text
from kotobridge.engines.pe_text import (
    ExeTextError, MenuItem, build_menu, build_string_block, join_menu_text, parse_menu,
    parse_string_block, split_menu_text,
)
from kotobridge.models import TranslationEntry


def _menu_bytes() -> bytes:
    def z(text):
        return text.encode("utf-16-le") + b"\0\0"
    # File(&F) [popup] > Quick save\tF9, separator, Exit(&X)  |  Config [popup, last] > Config(&C)...
    body = struct.pack("<H", 0x10) + z("ファイル(&F)")
    body += struct.pack("<HH", 0, 100) + z("クイックセーブ\tF9")
    body += struct.pack("<HH", 0, 0) + z("")
    body += struct.pack("<HH", 0x80, 101) + z("終了(&X)")
    body += struct.pack("<H", 0x10 | 0x80) + z("設定")
    body += struct.pack("<HH", 0x80, 102) + z("コンフィグ(&C)...")
    return struct.pack("<HH", 0, 0) + body


def test_menu_round_trips_byte_for_byte_and_finds_nested_items():
    data = _menu_bytes()
    items = parse_menu(data)
    assert build_menu(items) == data
    assert [i.text for i in items] == ["ファイル(&F)", "設定"]
    assert items[0].children[0].text == "クイックセーブ\tF9"


def test_menu_extended_format_is_refused():
    with pytest.raises(ExeTextError):
        parse_menu(struct.pack("<HH", 1, 0) + b"\0" * 8)


def test_string_block_round_trips():
    block = ["", "", "終了します。\nよろしいですか？"] + [""] * 13
    assert parse_string_block(build_string_block(block)) == block


@pytest.mark.parametrize("raw,expected", [
    ("ファイル(&F)", ("ファイル", "F", "")),
    ("クイックセーブ\tF9", ("クイックセーブ", "", "\tF9")),
    ("コンフィグ(&C)...", ("コンフィグ", "C", "...")),
    ("バージョン情報(&V)...\tF1", ("バージョン情報", "V", "...\tF1")),
    ("&Open", ("Open", "O", "")),
    ("設定", ("設定", "", "")),
])
def test_menu_caption_splitting(raw, expected):
    assert split_menu_text(raw) == expected


def test_translated_caption_keeps_accelerator_and_shortcut():
    assert join_menu_text("File", "F", "") == "&File"
    assert join_menu_text("Quick save", "", "\tF9") == "Quick save\tF9"
    assert join_menu_text("Config", "C", "...") == "&Config..."
    assert join_menu_text("Exit", "X", "") == "E&xit"
    assert join_menu_text("Fish & chips", "", "") == "Fish && chips"


class FakePE:
    def __init__(self, *_args, **_kwargs):
        pass

    def close(self):
        pass


def _plan(monkeypatch, entries):
    import pefile

    monkeypatch.setattr(pefile, "PE", FakePE)
    resources = [
        (pe_text.RT_STRING, 1, 1041, build_string_block(["", "", "終了します。", "", ""] + [""] * 11)),
        (pe_text.RT_MENU, "APP", 1041, _menu_bytes()),
    ]
    monkeypatch.setattr(pe_text, "_resources", lambda pe: iter(resources))
    return pe_text._plan_updates(Path("x.exe"), entries)


def _entry(source, locator, target):
    return TranslationEntry.build(source, "x.exe", [pe_text.LOCATOR_PREFIX, "x.exe", *locator], "", target)


def test_plan_rewrites_only_the_translated_resources(monkeypatch):
    updates = _plan(monkeypatch, [
        _entry("終了します。", ["string", 1, 1041, 2], "Quit the game?"),
        _entry("クイックセーブ", ["menu", "APP", 1041, [0, 0]], "Quick save"),
        _entry("ファイル", ["menu", "APP", 1041, [0]], "File"),
        _entry("終了", ["menu", "APP", 1041, [0, 2]], "終了"),  # unchanged: not written
    ])
    assert set(updates) == {(pe_text.RT_STRING, 1, 1041), (pe_text.RT_MENU, "APP", 1041)}
    assert parse_string_block(updates[(pe_text.RT_STRING, 1, 1041)])[2] == "Quit the game?"
    menu = parse_menu(updates[(pe_text.RT_MENU, "APP", 1041)])
    assert menu[0].text == "&File"
    assert menu[0].children[0].text == "Quick save\tF9"
    assert menu[0].children[2].text == "終了(&X)"      # untouched sibling
    assert menu[1].children[0].text == "コンフィグ(&C)..."


def test_plan_rejects_entries_that_no_longer_exist(monkeypatch):
    with pytest.raises(ExeTextError, match="no longer exist"):
        _plan(monkeypatch, [_entry("x", ["string", 9, 1041, 0], "y")])


def test_plan_requires_at_least_one_translation(monkeypatch):
    with pytest.raises(ExeTextError, match="no translated"):
        _plan(monkeypatch, [_entry("終了", ["menu", "APP", 1041, [0, 2]], "")])


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows refusal")
def test_writing_is_refused_off_windows(tmp_path):
    exe = tmp_path / "game.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(ExeTextError, match="needs Windows"):
        pe_text.write_translated_exe(exe, tmp_path / "out.exe", [])


def test_original_is_never_a_valid_output(tmp_path):
    exe = tmp_path / "game.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(ExeTextError, match="never overwritten"):
        pe_text.write_translated_exe(exe, exe, [])
