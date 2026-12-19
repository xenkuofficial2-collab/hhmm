from __future__ import annotations

import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from kotobridge.engines.malie import MalieAdapter
from kotobridge.models import TranslationEntry


def fake_inspection(root: Path, exec_paths: list[str] | None = None):
    return SimpleNamespace(
        root=str(root),
        engine="Malie System",
        confidence="very-high",
        executable=str(root / "malie.exe"),
        data_archives=["data/archive.lib"],
        loose_exec_files=list(["data/system/exec.dat"] if exec_paths is None else exec_paths),
    )


def _plain_lib_with_voice() -> bytes:
    header = bytearray(16)
    header[:4] = bytes((76, 73, 66, 0))
    struct.pack_into("<h", header, 8, 1)
    record = bytearray(0x30)
    record[:9] = b"voice.ogg"
    voice = b"unchanged voice data"
    struct.pack_into("<I", record, 0x24, len(voice))
    struct.pack_into("<I", record, 0x28, 16 + 0x30)
    return bytes(header + record + voice)


def make_game(tmp_path: Path) -> Path:
    root = tmp_path / "Kami no Yu"
    (root / "data" / "system").mkdir(parents=True)
    (root / "malie.exe").write_bytes(b"synthetic marker file")
    (root / "data" / "system" / "exec.dat").write_bytes(b"original EXEC bytes")
    (root / "data" / "archive.lib").write_bytes(_plain_lib_with_voice())
    return root


def test_malie_extracts_dialogue_names_and_choices_with_context(tmp_path: Path, monkeypatch):
    root = make_game(tmp_path)
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: fake_inspection(folder),
    )

    def fake_run_host(args, timeout=1800):
        assert args[0] == "malie-extract"
        assert Path(args[1]).read_bytes() == b"original EXEC bytes"
        Path(args[2]).write_text(
            '{"kind":"dialogue","index":2,"source":"おはよう！","context":"Malie dialogue · Chapter: Opening · Speaker: 美咲"}\n'
            '{"kind":"data","index":5,"source":"美咲","context":"Malie character name","tag":"Name"}\n'
            '{"kind":"data","index":8,"source":"行く","context":"Malie choice","tag":"Select"}\n',
            encoding="utf-8",
        )
        return {"success": True, "rows": 3}

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_run_host)
    entries = MalieAdapter().extract(root)

    assert [entry.source for entry in entries] == ["おはよう！", "美咲", "行く"]
    assert entries[0].file == "data/system/exec.dat"
    assert entries[0].locator == ["malie-vm", "data/system/exec.dat", "dialogue", 2]
    assert "Chapter: Opening" in entries[0].context
    assert entries[1].locator == ["malie-vm", "data/system/exec.dat", "data", 5, "Name"]
    assert entries[2].locator[-1] == "Select"


def test_malie_stages_only_changed_exec_and_leaves_original_untouched(tmp_path: Path, monkeypatch):
    root = make_game(tmp_path)
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: fake_inspection(folder),
    )

    dialogue = TranslationEntry.build(
        "おはよう！",
        "data/system/exec.dat",
        ["malie-vm", "data/system/exec.dat", "dialogue", 2],
        "Dialogue · Speaker: 美咲",
        "Good morning!",
    )
    name = TranslationEntry.build(
        "美咲",
        "data/system/exec.dat",
        ["malie-vm", "data/system/exec.dat", "data", 5, "Name"],
        "Character name",
        "Misaki",
    )

    def fake_run_host(args, timeout=1800):
        assert args[0] == "malie-insert"
        source, rows, output = map(Path, args[1:])
        assert source.read_bytes() == b"original EXEC bytes"
        row_data = [json.loads(line) for line in rows.read_text(encoding="utf-8").splitlines()]
        assert row_data == [
            {"kind": "dialogue", "index": 2, "source": "おはよう！", "target": "Good morning!"},
            {"kind": "data", "index": 5, "source": "美咲", "target": "Misaki", "tag": "Name"},
        ]
        output.write_bytes(b"rebuilt translated EXEC")
        return {"success": True, "rows_applied": 2}

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_run_host)
    staging = tmp_path / "patch-stage"
    written = MalieAdapter().export_patch_files(root, staging, [dialogue, name], "EN-US")

    assert written == ["data/system/exec.dat"]
    assert (staging / written[0]).read_bytes() == b"rebuilt translated EXEC"
    assert (root / "data" / "system" / "exec.dat").read_bytes() == b"original EXEC bytes"
    assert not (staging / "data" / "archive.lib").exists()


def test_malie_export_refuses_translation_that_drops_game_placeholder(tmp_path: Path, monkeypatch):
    root = make_game(tmp_path)
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: fake_inspection(folder),
    )
    entry = TranslationEntry.build(
        "こんにちは [player_name]",
        "data/system/exec.dat",
        ["malie-vm", "data/system/exec.dat", "dialogue", 2],
        "Dialogue",
        "Hello",
    )
    invoked = False

    def fake_run_host(args, timeout=1800):
        nonlocal invoked
        invoked = True
        raise AssertionError("The host must not run with a translation that loses a placeholder.")

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_run_host)
    with pytest.raises(ValueError, match="protected game tags/variables"):
        MalieAdapter().export_patch_files(root, tmp_path / "patch-stage", [entry], "EN-US")
    assert invoked is False


def test_malie_refuses_folder_with_no_valid_exec_resource(tmp_path: Path, monkeypatch):
    root = make_game(tmp_path)
    (root / "data" / "system" / "exec.dat").unlink()
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: fake_inspection(folder, []),
    )

    with pytest.raises(ValueError, match="could not find a script resource it can currently read"):
        MalieAdapter().extract(root)


def test_malie_probes_small_opaque_dat_as_raw_exec(tmp_path: Path, monkeypatch):
    root = tmp_path / "SampleMalieGame"
    data_dir = root / "data"
    data_dir.mkdir(parents=True)
    source = data_dir / "data5.dat"
    source.write_bytes(b"opaque candidate that is actually a valid EXEC fixture")
    original = source.read_bytes()

    inspection = SimpleNamespace(
        root=str(root),
        engine="Malie System",
        confidence="very-high",
        executable=str(root / "malie.exe"),
        has_data_directory=True,
        data_archives=["data/data5.dat"],
        resource_candidates=["data/data5.dat"],
        loose_exec_files=[],
    )
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: inspection,
    )
    host_calls = []

    def fake_run_host(args, timeout=1800):
        assert args[0] == "malie-extract"
        assert Path(args[1]).read_bytes() == original
        host_calls.append(args)
        Path(args[2]).write_text(
            '{"kind":"dialogue","index":4,"source":"こんにちは","context":"Malie dialogue"}\n',
            encoding="utf-8",
        )
        return {"success": True, "rows": 1}

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_run_host)
    entries = MalieAdapter().extract(root)

    assert len(entries) == 1
    assert entries[0].source == "こんにちは"
    assert entries[0].file == "data/data5.dat"
    assert entries[0].locator == ["malie-vm", "data/data5.dat", "dialogue", 4]
    assert len(host_calls) == 2
    assert source.read_bytes() == original


def test_malie_raw_exec_probe_skips_oversized_files(tmp_path: Path, monkeypatch):
    root = tmp_path / "SampleMalieGame"
    data_dir = root / "data"
    data_dir.mkdir(parents=True)
    oversized = data_dir / "data1.dat"
    with oversized.open("wb") as stream:
        stream.truncate(32 * 1024 * 1024 + 1)

    invoked = False

    def fake_run_host(args, timeout=1800):
        nonlocal invoked
        invoked = True
        raise AssertionError("Oversized archives must never be passed to the raw EXEC parser.")

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_run_host)
    found, diagnostics = MalieAdapter._probe_raw_exec_candidates(
        root, ["data/data1.dat"]
    )

    assert found == []
    assert invoked is False
    assert any("exceeds the 32 MiB per-file limit" in item for item in diagnostics)


def test_malie_rejects_unsafe_exec_locator_before_host_call(tmp_path: Path, monkeypatch):
    root = make_game(tmp_path)
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: fake_inspection(folder),
    )
    entry = TranslationEntry.build(
        "Original",
        "../outside/exec.dat",
        ["malie-vm", "../outside/exec.dat", "dialogue", 0],
        "Dialogue",
        "Translated",
    )
    invoked = False

    def fake_run_host(args, timeout=1800):
        nonlocal invoked
        invoked = True
        raise AssertionError("Unsafe paths must be rejected before the native host runs.")

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_run_host)
    with pytest.raises(ValueError, match="Unsafe Malie resource path"):
        MalieAdapter().export_patch_files(root, tmp_path / "patch-stage", [entry], "EN-US")
    assert invoked is False


def test_malie_tag_attribute_text_is_extracted_and_written_back_by_tag(tmp_path: Path, monkeypatch):
    root = make_game(tmp_path)
    monkeypatch.setattr("kotobridge.engines.malie.inspect_malie_game_folder", lambda folder: fake_inspection(folder))

    def fake_extract(args, timeout=1800):
        Path(args[2]).write_text(
            '{"kind":"data","index":116,"source":"プロローグ","context":"Malie chapter title","tag":"attr:name"}\n'
            '{"kind":"data","index":39,"source":"嘉人","context":"Malie character nameplate","tag":"attr:wb-name"}\n'
            '{"kind":"data","index":39,"source":"嘉人","context":"Malie character name","tag":"Name"}\n',
            encoding="utf-8",
        )
        return {"success": True, "rows": 3}

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_extract)
    entries = MalieAdapter().extract(root)
    assert [entry.locator[-1] for entry in entries] == ["attr:name", "attr:wb-name", "Name"]

    entries[0].target, entries[1].target, entries[2].target = "Prologue", "Yoshito", "嘉人"  # last one unchanged

    def fake_insert(args, timeout=1800):
        rows = [json.loads(line) for line in Path(args[2]).read_text(encoding="utf-8").splitlines()]
        # An unchanged row is not written, and a name and a nameplate at the same index stay distinct.
        assert [(row["tag"], row["target"]) for row in rows] == [("attr:name", "Prologue"), ("attr:wb-name", "Yoshito")]
        Path(args[3]).write_bytes(b"rebuilt")
        return {"success": True, "rows_applied": 2}

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_insert)
    assert MalieAdapter().export_patch_files(root, tmp_path / "stage", entries, "EN-US") == ["data/system/exec.dat"]


def test_exe_rows_never_reach_the_script_exporter(tmp_path: Path, monkeypatch):
    from kotobridge.engines.pe_text import LOCATOR_PREFIX

    root = make_game(tmp_path)
    monkeypatch.setattr("kotobridge.engines.malie.inspect_malie_game_folder", lambda folder: fake_inspection(folder))
    exe_row = TranslationEntry.build("終了", "malie.exe", [LOCATOR_PREFIX, "malie.exe", "menu", "APP", 1041, [0]], "", "Quit")
    with pytest.raises(ValueError, match="no translated Malie"):
        MalieAdapter().export_patch_files(root, tmp_path / "stage2", [exe_row], "EN-US")
