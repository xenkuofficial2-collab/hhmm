from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from kotobridge.engines.malie_camellia import profile_for_game
from kotobridge.engines.malie_cfi import MalieCfiProfile, decrypt_block, encrypt_block
from kotobridge.engines.malie_libu import EncryptedMalieLibUArchive
from kotobridge.engines.malie_probe import inspect_malie_game_folder


PROFILE = MalieCfiProfile(
    name="CFI test vector",
    alignment=4096,
    key=bytes.fromhex("030a11181f262d343b424950575e656c737a81888f969da4abb2b9c0c7ced5dc"),
    rotate_key=(0x12345678, 0x9ABCDEF0, 0x0F1E2D3C, 0x4B5A6978),
)


def test_cfi_block_matches_fixed_reference_vector():
    clear = bytes.fromhex("00112233445566778899aabbccddeeff")
    encrypted = bytes.fromhex("a615267368330e5da847fd1274747474")
    assert encrypt_block(clear, 0x1230, PROFILE) == encrypted
    assert decrypt_block(encrypted, 0x1230, PROFILE) == clear


def _encrypt_cfi_stream(clear: bytes, profile: MalieCfiProfile) -> bytes:
    assert len(clear) % 16 == 0
    return b"".join(
        encrypt_block(clear[offset:offset + 16], offset, profile)
        for offset in range(0, len(clear), 16)
    )


def _one_entry_libu(payload: bytes) -> bytes:
    name = "exec.dat".encode("utf-16le")
    header = bytearray(16)
    header[:4] = b"LIBU"
    struct.pack_into("<i", header, 8, 1)
    record = bytearray(0x50)
    record[:len(name)] = name
    struct.pack_into("<I", record, 0x44, len(payload))
    struct.pack_into("<q", record, 0x48, 16 + 0x50)
    padded = payload + bytes((-len(payload)) % 16)
    return bytes(header + record + padded)


def test_cfi_encrypted_libu_can_extract_and_rebuild_exec(tmp_path: Path):
    original_exec = b"synthetic Malie EXEC payload"
    source = tmp_path / "game.libu"
    source.write_bytes(_encrypt_cfi_stream(_one_entry_libu(original_exec), PROFILE))

    archive = EncryptedMalieLibUArchive.open(source, PROFILE)
    assert archive.format == "LIBU"
    assert archive.exec_entries() == ["exec.dat"]
    assert archive.read_entry("exec.dat") == original_exec

    rebuilt_path = tmp_path / "rebuilt.libu"
    replacement = b"translated EXEC payload"
    archive.write_rebuilt(rebuilt_path, {"exec.dat": replacement})
    rebuilt = EncryptedMalieLibUArchive.open(rebuilt_path, PROFILE)
    assert rebuilt.read_entry("exec.dat") == replacement
    assert source.read_bytes() != rebuilt_path.read_bytes()


def test_custom_cfi_profile_is_loaded_without_external_archive_tools(tmp_path: Path):
    config = {
        "name": "A locally supplied Malie profile",
        "algorithm": "cfi",
        "alignment": 4096,
        "key": PROFILE.key.hex(),
        "rotate_key": list(PROFILE.rotate_key),
    }
    (tmp_path / "kotobridge-malie-profile.json").write_text(
        json.dumps(config), encoding="utf-8"
    )
    loaded = profile_for_game(tmp_path)
    assert isinstance(loaded, MalieCfiProfile)
    assert loaded.key == PROFILE.key
    assert loaded.rotate_key == PROFILE.rotate_key


def test_custom_malie_profile_rejects_invalid_key_material(tmp_path: Path):
    (tmp_path / "kotobridge-malie-profile.json").write_text(
        json.dumps({
            "name": "broken", "algorithm": "cfi", "alignment": 4096,
            "key": "abcd", "rotate_key": [1, 2, 3, 4],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="64-character hexadecimal key"):
        profile_for_game(tmp_path)


def _make_malie_pe() -> bytes:
    # Match the structurally valid PE fixture used by the core Malie probe tests.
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
    data[0x360:0x36D] = b"Malie System\x00"
    return bytes(data)

def test_malie_inventory_includes_sdp_and_libu_resources(tmp_path: Path):
    (tmp_path / "malie.exe").write_bytes(_make_malie_pe())
    (tmp_path / "kDays.dll").write_bytes(b"fixture")
    data = tmp_path / "data"
    data.mkdir()
    (data / "resource.sdp").write_bytes(b"LIB\0" + bytes(32))
    (data / "encrypted.libu").write_bytes(bytes(64))

    inspection = inspect_malie_game_folder(tmp_path)
    assert inspection.engine == "Malie System"
    assert "data/resource.sdp" in (inspection.data_archives or [])
    assert "data/encrypted.libu" in (inspection.data_archives or [])
