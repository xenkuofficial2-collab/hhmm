from __future__ import annotations

import struct
from pathlib import Path

from kotobridge.engines.malie_probe import inspect_malie_game_folder, inspect_pe_for_malie


def make_malie_pe(path: Path, *, include_engine_marker: bool = True) -> Path:
    """Create a tiny synthetic PE32 with a kDays.dll import for parser tests."""
    data = bytearray(0x400)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", data, 0x84, 0x014C, 1, 0, 0, 0, 224, 0x010F)

    optional = 0x98
    struct.pack_into("<H", data, optional, 0x10B)
    struct.pack_into("<II", data, optional + 96 + 8, 0x1100, 40)

    section = optional + 224
    data[section:section + 8] = b".rdata\x00\x00"
    struct.pack_into("<IIII", data, section + 8, 0x200, 0x1000, 0x200, 0x200)

    struct.pack_into("<IIIII", data, 0x300, 0, 0, 0, 0x1140, 0)
    data[0x340:0x34A] = b"kDays.dll\x00"
    if include_engine_marker:
        data[0x360:0x36D] = b"Malie System\x00"

    path.write_bytes(data)
    return path


def test_inspect_pe_detects_embedded_engine_marker_and_kdays_import(tmp_path: Path) -> None:
    evidence = inspect_pe_for_malie(make_malie_pe(tmp_path / "malie.exe"))

    assert evidence.is_malie is True
    assert evidence.confidence == "very-high"
    assert evidence.machine == "x86"
    assert evidence.pe_kind == "PE32"
    assert "kdays.dll" in evidence.imported_dlls
    assert evidence.embedded_malie_string is True


def test_inspect_pe_does_not_detect_unrelated_executable(tmp_path: Path) -> None:
    evidence = inspect_pe_for_malie(
        make_malie_pe(tmp_path / "unrelated.exe", include_engine_marker=False)
    )

    assert evidence.is_malie is False
    assert evidence.confidence == "none"


def test_game_folder_inventory_finds_nested_resources_without_following_links(tmp_path: Path) -> None:
    make_malie_pe(tmp_path / "malie.exe")
    (tmp_path / "kDays.dll").write_bytes(b"fixture")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "system").mkdir()
    (tmp_path / "data" / "system" / "exec.dat").write_bytes(b"fixture")
    (tmp_path / "data" / "archive.lib").write_bytes(b"fixture")
    (tmp_path / "data" / "archive_payload.bin").write_bytes(b"LIB\x00fixture")
    (tmp_path / "data" / "voice" / "pack").mkdir(parents=True)
    (tmp_path / "data" / "voice" / "pack" / "stream.lib").write_bytes(b"fixture")
    (tmp_path / "data" / "scripts").mkdir()
    (tmp_path / "data" / "scripts" / "exec_extra.dat").write_bytes(b"fixture")

    inspection = inspect_malie_game_folder(tmp_path)

    assert inspection.engine == "Malie System"
    assert inspection.has_data_directory is True
    assert "data/system/exec.dat" in inspection.loose_exec_files
    assert "data/scripts/exec_extra.dat" in inspection.loose_exec_files
    assert "data/archive.lib" in inspection.data_archives
    assert "data/archive_payload.bin" in inspection.data_archives
    assert "data/archive_payload.bin" in inspection.resource_candidates
    assert "data/voice/pack/stream.lib" in inspection.data_archives
    assert "kDays.dll" in inspection.malie_support_files
