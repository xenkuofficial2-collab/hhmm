from __future__ import annotations

import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from kotobridge.engines.malie import MalieAdapter
from kotobridge.engines.malie_archive import MalieArchive, MalieArchiveError
from kotobridge.models import TranslationEntry


def build_lib(files: list[tuple[str, bytes]]) -> bytes:
    header = bytearray(16)
    header[:4] = b"LIB\0"
    struct.pack_into("<h", header, 8, len(files))
    data_offset = 16 + len(files) * 0x30
    records = bytearray()
    payload = bytearray()
    for name, data in files:
        encoded = name.encode("cp932")
        assert len(encoded) <= 0x24
        record = bytearray(0x30)
        record[:len(encoded)] = encoded
        struct.pack_into("<I", record, 0x24, len(data))
        struct.pack_into("<I", record, 0x28, data_offset + len(payload))
        records.extend(record)
        payload.extend(data)
    return bytes(header + records + payload)


def build_libu(files: list[tuple[str, bytes]]) -> bytes:
    header = bytearray(16)
    header[:4] = b"LIBU"
    struct.pack_into("<i", header, 8, len(files))
    data_offset = 16 + len(files) * 0x50
    records = bytearray()
    payload = bytearray()
    for name, data in files:
        encoded = name.encode("utf-16le")
        record = bytearray(0x50)
        record[:len(encoded)] = encoded
        struct.pack_into("<I", record, 0x44, len(data))
        struct.pack_into("<q", record, 0x48, data_offset + len(payload))
        records.extend(record)
        payload.extend(data)
    return bytes(header + records + payload)


def create_archive_game(tmp_path: Path, signature: str = "LIB") -> tuple[Path, bytes]:
    root = tmp_path / "Kami no Yu"
    (root / "data").mkdir(parents=True)
    (root / "malie.exe").write_bytes(b"synthetic Malie marker")
    original_exec = b"original nested EXEC bytes"
    inner = build_lib([("exec.dat", original_exec), ("config.ini", b"keep this config")])
    builder = build_lib if signature == "LIB" else build_libu
    archive_bytes = builder([("system", inner), ("voice.ogg", b"unchanged voice bytes")])
    (root / "data" / "resources.lib").write_bytes(archive_bytes)
    return root, original_exec


def fake_inspection(root: Path):
    return SimpleNamespace(
        root=str(root),
        engine="Malie System",
        confidence="very-high",
        executable=str(root / "malie.exe"),
        data_archives=["data/resources.lib"],
        loose_exec_files=[],
    )


@pytest.mark.parametrize("signature", ["LIB", "LIBU"])
def test_extracts_exec_from_nested_plain_archive(tmp_path: Path, monkeypatch, signature: str):
    root, original_exec = create_archive_game(tmp_path, signature)
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: fake_inspection(folder),
    )

    def fake_run_host(args, timeout=1800):
        assert args[0] == "malie-extract"
        assert Path(args[1]).read_bytes() == original_exec
        Path(args[2]).write_text(
            '{"kind":"dialogue","index":3,"source":"こんにちは","context":"Malie dialogue · Chapter: First"}\n',
            encoding="utf-8",
        )
        return {"success": True, "rows": 1}

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_run_host)
    entries = MalieAdapter().extract(root)

    assert len(entries) == 1
    assert entries[0].source == "こんにちは"
    assert entries[0].file == "data/resources.lib"
    assert entries[0].locator == [
        "malie-vm-archive", "data/resources.lib", "system/exec.dat", "dialogue", 3
    ]
    assert "Archive entry: system/exec.dat" in entries[0].context


@pytest.mark.parametrize("signature", ["LIB", "LIBU"])
def test_rebuilds_only_nested_exec_entry_and_preserves_archive_assets(
    tmp_path: Path, monkeypatch, signature: str
):
    root, original_exec = create_archive_game(tmp_path, signature)
    archive_path = root / "data" / "resources.lib"
    original_archive = archive_path.read_bytes()
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: fake_inspection(folder),
    )
    entry = TranslationEntry.build(
        "こんにちは",
        "data/resources.lib",
        ["malie-vm-archive", "data/resources.lib", "system/exec.dat", "dialogue", 3],
        "Dialogue · Chapter: First",
        "Hello from KotoBridge",
    )

    def fake_run_host(args, timeout=1800):
        assert args[0] == "malie-insert"
        source, rows, output = map(Path, args[1:])
        assert source.read_bytes() == original_exec
        payload = [json.loads(line) for line in rows.read_text(encoding="utf-8").splitlines()]
        assert payload == [{
            "kind": "dialogue",
            "index": 3,
            "source": "こんにちは",
            "target": "Hello from KotoBridge",
        }]
        output.write_bytes(b"rebuilt and round-trip-validated EXEC")
        return {"success": True, "rows_applied": 1}

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_run_host)
    staging = tmp_path / "staging"
    written = MalieAdapter().export_patch_files(root, staging, [entry], "EN-US")

    assert written == ["data/resources.lib"]
    rebuilt = MalieArchive.open(staging / "data" / "resources.lib")
    assert rebuilt.read_entry("system/exec.dat") == b"rebuilt and round-trip-validated EXEC"
    assert rebuilt.read_entry("system/config.ini") == b"keep this config"
    assert rebuilt.read_entry("voice.ogg") == b"unchanged voice bytes"
    assert archive_path.read_bytes() == original_archive



def test_extracts_exec_from_plain_lib_with_bin_extension(tmp_path: Path, monkeypatch):
    root, original_exec = create_archive_game(tmp_path)
    original_path = root / "data" / "resources.lib"
    binary_archive = root / "data" / "resources.bin"
    original_path.rename(binary_archive)

    inspection = fake_inspection(root)
    inspection.data_archives = ["data/resources.bin"]
    inspection.resource_candidates = ["data/resources.bin"]
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: inspection,
    )

    def fake_run_host(args, timeout=1800):
        assert args[0] == "malie-extract"
        assert Path(args[1]).read_bytes() == original_exec
        Path(args[2]).write_text(
            '{"kind":"dialogue","index":1,"source":"こんにちは","context":"Malie dialogue"}\n',
            encoding="utf-8",
        )
        return {"success": True, "rows": 1}

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_run_host)
    entries = MalieAdapter().extract(root)

    assert len(entries) == 1
    assert entries[0].source == "こんにちは"
    assert entries[0].file == "data/resources.bin"


def test_rejects_encrypted_archive_before_creating_partial_translation(tmp_path: Path, monkeypatch):
    root = tmp_path / "Kami no Yu"
    (root / "data").mkdir(parents=True)
    (root / "malie.exe").write_bytes(b"synthetic Malie marker")
    (root / "data" / "resources.lib").write_bytes(b"LIBP" + b"\0" * 128)
    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        lambda folder: fake_inspection(folder),
    )

    with pytest.raises(ValueError, match="encrypted LIBP"):
        MalieAdapter().extract(root)


def test_profile_fingerprint_diagnostic_scope_is_explicit():
    # The user-facing report must distinguish a narrow marker miss from a
    # definitive archive-format rejection and disclose skipped raw-EXEC tests.
    from kotobridge.engines.malie import _MALIE_PROFILE_DIAGNOSTIC_GUIDANCE

    assert "does not prove the file is not Malie" in _MALIE_PROFILE_DIAGNOSTIC_GUIDANCE
    assert "was not tested by the VM parser" in _MALIE_PROFILE_DIAGNOSTIC_GUIDANCE
    assert "metadata-only" in _MALIE_PROFILE_DIAGNOSTIC_GUIDANCE
