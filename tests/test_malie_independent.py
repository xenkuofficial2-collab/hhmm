"""Malie extraction must be self-contained: no external archive tools, clear failures."""
from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from kotobridge.engines import malie
from kotobridge.engines.malie import MalieAdapter
from kotobridge.engines.malie_exec_probe import describe_exec, looks_like_vm_table
from kotobridge.models import TranslationEntry


def _vm_table(name: str = "Var") -> bytes:
    raw = name.encode("utf-16le") + b"\0\0"
    return struct.pack("<II", 1, 0x80000000 | len(raw)) + raw + b"\0" * 64


def test_malie_adapter_has_no_garbro_dependency():
    assert not hasattr(malie, "garbro")
    source = Path(malie.__file__).read_text(encoding="utf-8")
    assert "import garbro" not in source and "garbro." not in source


def test_extract_never_launches_garbro(tmp_path: Path, monkeypatch):
    root = tmp_path / "Game"
    (root / "data").mkdir(parents=True)
    (root / "malie.exe").write_bytes(b"exe")
    (root / "data" / "data2.dat").write_bytes(os.urandom(4096))

    def boom(*_a, **_k):
        raise AssertionError("GARbro must not be used for Malie extraction")

    monkeypatch.setattr("kotobridge.garbro._run", boom)
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda r: SimpleNamespace(
            root=str(r), engine="Malie System", confidence="very-high", executable=str(r / "malie.exe"),
            has_data_directory=True, data_archives=["data/data2.dat"], resource_candidates=["data/data2.dat"],
            loose_exec_files=[], malie_support_files=[], notes=[],
        ),
    )
    monkeypatch.setattr("kotobridge.engines.malie._run_host", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("not an EXEC")))
    with pytest.raises(ValueError) as caught:
        MalieAdapter().extract(root)
    assert "GARbro" not in str(caught.value)


def test_legacy_garbro_locator_gets_actionable_message(tmp_path: Path):
    entry = TranslationEntry.build(
        "こんにちは", "data/packed.bin",
        ["malie-vm-garbro-archive", "data/packed.bin", "scripts/EXEC.DAT", "dialogue", 7],
        "Malie dialogue", "Hello",
    )
    game = tmp_path / "game"
    game.mkdir()
    stage = tmp_path / "stage"
    with pytest.raises(ValueError, match="Re-open the game folder"):
        MalieAdapter().export_patch_files(game, stage, [entry], "EN-US")


def test_looks_like_vm_table():
    assert looks_like_vm_table(_vm_table())
    assert not looks_like_vm_table(os.urandom(64))
    assert not looks_like_vm_table(b"\0" * 4)


def test_describe_exec_classifies_common_failures():
    table = _vm_table()
    assert "variable table is present at offset 0" in describe_exec(table)
    assert "wrapper header" in describe_exec(b"\x01\x02\x03\x04" * 3 + table)
    assert "zlib-compressed" in describe_exec(zlib.compress(table * 4))
    assert "random" in describe_exec(os.urandom(4096))
    assert "begins" in describe_exec(b"\x07" * 40)


def test_exec_failure_message_contains_analysis():
    message = MalieAdapter._explain_failure(RuntimeError("boom"), os.urandom(512))
    assert message.startswith("boom")
    assert "Analysis:" in message and "entropy" in message
