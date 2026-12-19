from __future__ import annotations

import struct
from dataclasses import replace
from pathlib import Path

import pytest

from kotobridge.engines.malie_archive import EncryptedMalieArchive, MalieArchiveError
from kotobridge.engines.malie_libu import EncryptedMalieLibUArchive
from kotobridge.engines.malie_camellia import (
    KAMINOYU_PROFILE,
    decrypt_block,
    encrypt_block,
    _T1,
    _T2,
    _T3,
    _T4,
)
from kotobridge.engines.malie import MalieAdapter


def _align(value: int, alignment: int) -> int:
    return (value + alignment - 1) & ~(alignment - 1)


def _encrypt_range(clear: bytes, offset: int = 0) -> bytes:
    assert len(clear) % 16 == 0
    return b"".join(
        encrypt_block(clear[index:index + 16], offset + index, KAMINOYU_PROFILE)
        for index in range(0, len(clear), 16)
    )


def build_encrypted_libp(files: list[tuple[str, bytes]], *, trim_final_padding: bool = False, alignment: int | None = None) -> bytes:
    alignment = alignment or KAMINOYU_PROFILE.alignment
    assert files
    assert len(files) + 1 <= 100_000
    record_count = len(files) + 1
    header = bytearray(16)
    header[:4] = b"LIBP"
    struct.pack_into("<II", header, 4, record_count, len(files))

    records = [bytearray(0x20)]
    struct.pack_into("<I", records[0], 0x18, 1)
    struct.pack_into("<I", records[0], 0x1C, len(files))

    offsets: list[int] = []
    payloads: list[tuple[int, bytes, int]] = []
    cursor_units = 0
    for file_number, (name, payload) in enumerate(files):
        encoded = name.encode("cp932")
        assert 0 < len(encoded) <= 20
        record = bytearray(0x20)
        record[:len(encoded)] = encoded
        # The format stores a 16-bit flag at 0x16; the reader sees it in the
        # high half of its 32-bit flags value (0x00010000).
        struct.pack_into("<H", record, 0x16, 1)
        struct.pack_into("<I", record, 0x18, file_number)
        struct.pack_into("<I", record, 0x1C, len(payload))
        records.append(record)
        offsets.append(cursor_units)
        full_padding = _align(len(payload), alignment)
        stored_padding = (
            _align(len(payload), 16)
            if trim_final_padding and file_number == len(files) - 1
            else full_padding
        )
        payloads.append((cursor_units * 0x400, payload, stored_padding))
        cursor_units += full_padding // 0x400

    index_data = b"".join(records)
    offset_data = b"".join(struct.pack("<I", value) for value in offsets)
    raw_end = 16 + len(index_data) + len(offset_data)
    data_base = _align(raw_end, alignment)
    total_size = (
        data_base + payloads[-1][0] + payloads[-1][2]
        if trim_final_padding and payloads
        else data_base + cursor_units * 0x400
    )
    plain = bytearray(total_size)
    plain[:16] = header
    plain[16:16 + len(index_data)] = index_data
    plain[16 + len(index_data):raw_end] = offset_data

    for relative_offset, payload, stored_padding in payloads:
        absolute = data_base + relative_offset
        padded = payload + b"\0" * (stored_padding - len(payload))
        plain[absolute:absolute + len(padded)] = padded

    encrypted = bytearray(len(plain))
    for offset in range(0, len(plain), 16):
        encrypted[offset:offset + 16] = encrypt_block(
            plain[offset:offset + 16], offset, KAMINOYU_PROFILE
        )
    return bytes(encrypted)





def test_camellia_sbox_tables_match_reference_byte_rotations():
    # Fixed values from MalieDatPacker/camellia_tables.h. This is deliberately
    # independent of encrypt/decrypt round trips, which could hide paired errors.
    assert _T1[0] == 0x70707000
    assert _T2[0] == 0x00E0E0E0
    assert _T2[1] == 0x00050505
    assert _T3[0] == 0x38003838
    assert _T3[1] == 0x41004141
    assert _T4[0] == 0x70700070
    assert _T4[1] == 0x2C2C002C


def test_kamino_camellia_block_cipher_round_trips_at_different_offsets():
    block = bytes.fromhex("00112233445566778899aabbccddeeff")
    for offset in (0, 16, 4096, 0x12340):
        encrypted = encrypt_block(block, offset, KAMINOYU_PROFILE)
        assert encrypted != block
        assert decrypt_block(encrypted, offset, KAMINOYU_PROFILE) == block


def test_libp_empty_root_marker_fingerprint_matches_standard_archive(tmp_path: Path):
    path = tmp_path / "data1.dat"
    path.write_bytes(build_encrypted_libp([
        ("exec.dat", b"script"),
        ("voice.dat", b"audio"),
    ]))

    result = MalieAdapter._probe_libp_empty_root_marker(path, KAMINOYU_PROFILE)

    assert result == "MATCH: decrypts to the expected 16 zero bytes"


def test_libp_empty_root_marker_fingerprint_rejects_wrong_profile(tmp_path: Path):
    path = tmp_path / "data1.dat"
    path.write_bytes(build_encrypted_libp([("exec.dat", b"script")]))
    wrong_key = (KAMINOYU_PROFILE.key[0] ^ 0x01020304,) + KAMINOYU_PROFILE.key[1:]
    wrong_profile = replace(KAMINOYU_PROFILE, key=wrong_key)

    result = MalieAdapter._probe_libp_empty_root_marker(path, wrong_profile)

    assert result.startswith("NO MATCH:")
    assert "decrypted marker is" in result


def test_encrypted_libp_reads_index_offsets_and_exec_entries(tmp_path: Path):
    expected_exec = b"EXEC script resource test"
    expected_voice = b"unchanged voice/resource data"
    path = tmp_path / "data1.dat"
    path.write_bytes(build_encrypted_libp([
        ("exec.dat", expected_exec),
        ("voice.dat", expected_voice),
    ]))

    archive = EncryptedMalieArchive.open(path, KAMINOYU_PROFILE)

    assert archive.format == "LIBP"
    assert archive.files == ("exec.dat", "voice.dat")
    assert archive.exec_entries() == ["exec.dat"]
    assert archive.read_entry("EXEC.DAT") == expected_exec
    assert archive.read_entry("voice.dat") == expected_voice


def test_encrypted_libp_rebuild_appends_exec_and_preserves_untouched_ciphertext(tmp_path: Path):
    path = tmp_path / "original.dat"
    original_exec = b"original executable script chunk"
    original_voice = b"voice data must stay byte-for-byte unchanged"
    path.write_bytes(build_encrypted_libp([
        ("exec.dat", original_exec),
        ("voice.dat", original_voice),
    ]))
    original = EncryptedMalieArchive.open(path, KAMINOYU_PROFILE)
    original_voice_range = next(
        entry for entry in original._files.values() if entry.name == "voice.dat"
    )
    source_bytes = path.read_bytes()
    voice_ciphertext = source_bytes[
        original_voice_range.data_offset:
        original_voice_range.data_offset + _align(original_voice_range.size, 16)
    ]

    output = tmp_path / "patched.dat"
    replacement = b"translated script text that has expanded quite a bit"
    original.write_rebuilt(output, {"exec.dat": replacement})

    rebuilt = EncryptedMalieArchive.open(output, KAMINOYU_PROFILE)
    assert rebuilt.read_entry("exec.dat") == replacement
    assert rebuilt.read_entry("voice.dat") == original_voice
    rebuilt_voice_range = next(
        entry for entry in rebuilt._files.values() if entry.name == "voice.dat"
    )
    rebuilt_voice_ciphertext = output.read_bytes()[
        rebuilt_voice_range.data_offset:
        rebuilt_voice_range.data_offset + _align(rebuilt_voice_range.size, 16)
    ]
    assert rebuilt_voice_ciphertext == voice_ciphertext
    assert path.read_bytes() == source_bytes
    assert output.stat().st_size > path.stat().st_size


def test_encrypted_libp_rejects_unmatched_profile_without_mutating_source(tmp_path: Path):
    path = tmp_path / "random.dat"
    path.write_bytes(build_encrypted_libp([("exec.dat", b"script")]))
    original = path.read_bytes()
    wrong_key = (KAMINOYU_PROFILE.key[0] ^ 0x01020304,) + KAMINOYU_PROFILE.key[1:]
    profile = replace(KAMINOYU_PROFILE, key=wrong_key)

    with pytest.raises(MalieArchiveError, match="signature"):
        EncryptedMalieArchive.open(path, profile)

    assert path.read_bytes() == original


def test_kaminoyu_archive_scanner_uses_the_game_profile(tmp_path: Path):
    root = tmp_path / "Kaminoyu"
    data_dir = root / "data"
    data_dir.mkdir(parents=True)
    archive_path = data_dir / "data1.dat"
    archive_path.write_bytes(build_encrypted_libp([
        ("exec.dat", b"script"),
        ("bgm.dat", b"audio"),
    ]))

    result = MalieAdapter._archives_with_exec(root, ["data/data1.dat"])

    assert len(result) == 1
    relative, archive, exec_names = result[0]
    assert relative == "data/data1.dat"
    assert isinstance(archive, EncryptedMalieArchive)
    assert exec_names == ["exec.dat"]
    assert archive.read_entry("exec.dat") == b"script"


def test_encrypted_libp_rebuild_encrypts_alignment_gap_before_appending(tmp_path: Path):
    path = tmp_path / "short-tail.dat"
    original_exec = b"original EXEC"
    original_voice = b"last resource ends before 4 KiB boundary"
    path.write_bytes(build_encrypted_libp([
        ("exec.dat", original_exec),
        ("voice.dat", original_voice),
    ], trim_final_padding=True))
    original = EncryptedMalieArchive.open(path, KAMINOYU_PROFILE)
    assert original.file_size % KAMINOYU_PROFILE.alignment != 0
    original_size = path.stat().st_size

    output = tmp_path / "short-tail-patched.dat"
    replacement = b"script with a longer translated line"
    original.write_rebuilt(output, {"exec.dat": replacement})

    rebuilt = EncryptedMalieArchive.open(output, KAMINOYU_PROFILE)
    assert rebuilt.read_entry("exec.dat") == replacement
    assert rebuilt.read_entry("voice.dat") == original_voice

    changed_entry = next(entry for entry in rebuilt._files.values() if entry.name == "exec.dat")
    append_start = rebuilt.data_base + (rebuilt.offsets[changed_entry.offset_index] << 10)
    output_bytes = output.read_bytes()
    gap = output_bytes[original_size:append_start]
    assert len(gap) % 16 == 0
    for offset in range(0, len(gap), 16):
        assert decrypt_block(gap[offset:offset + 16], original_size + offset, KAMINOYU_PROFILE) == bytes(16)


def build_encrypted_libu(files: list[tuple[str, bytes]]) -> bytes:
    """Build a small nested encrypted LIBU fixture using the Kaminoyu profile."""
    assert files
    root_base = 0
    child_base = 0x60
    child_index_start = child_base + 0x10
    child_data_start = child_index_start + len(files) * 0x50
    cursor = _align(child_data_start, 16)
    records: list[bytearray] = []
    payloads: list[tuple[int, bytes]] = []
    for name, payload in files:
        record = bytearray(0x50)
        encoded = name.encode("utf-16le")
        assert 0 < len(encoded) <= 0x42
        record[:len(encoded)] = encoded
        struct.pack_into("<I", record, 0x44, len(payload))
        struct.pack_into("<q", record, 0x48, cursor - child_base)
        records.append(record)
        payloads.append((cursor, payload))
        cursor += _align(len(payload), 16)
    plain = bytearray(_align(cursor, 16))

    root_header = bytearray(16)
    root_header[:4] = b"LIBU"
    struct.pack_into("<II", root_header, 4, 0, 1)
    plain[root_base:root_base + 16] = root_header

    root_record = bytearray(0x50)
    folder_name = "data".encode("utf-16le")
    root_record[:len(folder_name)] = folder_name
    struct.pack_into("<I", root_record, 0x44, len(files))
    struct.pack_into("<q", root_record, 0x48, child_base - root_base)
    plain[0x10:0x10 + 0x50] = root_record

    child_header = bytearray(16)
    child_header[:4] = b"LIBU"
    struct.pack_into("<II", child_header, 4, 0, len(files))
    plain[child_base:child_base + 16] = child_header
    for index, record in enumerate(records):
        start = child_index_start + index * 0x50
        plain[start:start + 0x50] = record
    for offset, payload in payloads:
        plain[offset:offset + len(payload)] = payload

    encrypted = bytearray(len(plain))
    for offset in range(0, len(plain), 16):
        encrypted[offset:offset + 16] = encrypt_block(
            plain[offset:offset + 16], offset, KAMINOYU_PROFILE
        )
    return bytes(encrypted)


def test_encrypted_libu_reads_nested_unicode_index_and_exec_entries(tmp_path: Path):
    expected_exec = b"EXEC script stored in a nested LIBU directory"
    expected_voice = b"voice resource"
    path = tmp_path / "data1.dat"
    path.write_bytes(build_encrypted_libu([
        ("exec.dat", expected_exec),
        ("voice.dat", expected_voice),
    ]))

    archive = EncryptedMalieLibUArchive.open(path, KAMINOYU_PROFILE)

    assert archive.format == "LIBU"
    assert archive.files == ("data/exec.dat", "data/voice.dat")
    assert archive.exec_entries() == ["data/exec.dat"]
    assert archive.read_entry("DATA/EXEC.DAT") == expected_exec
    assert archive.read_entry("data/voice.dat") == expected_voice


def test_encrypted_libu_rebuild_appends_changed_file_and_preserves_other_ciphertext(tmp_path: Path):
    path = tmp_path / "original.dat"
    original_exec = b"original EXEC script"
    original_voice = b"voice data that must remain untouched"
    path.write_bytes(build_encrypted_libu([
        ("exec.dat", original_exec),
        ("voice.dat", original_voice),
    ]))
    archive = EncryptedMalieLibUArchive.open(path, KAMINOYU_PROFILE)
    voice = archive._files["data/voice.dat"]
    source_bytes = path.read_bytes()
    original_voice_ciphertext = source_bytes[
        voice.data_offset:voice.data_offset + _align(voice.size, 16)
    ]

    output = tmp_path / "patched.dat"
    replacement = b"translated script which is now longer than before"
    archive.write_rebuilt(output, {"data/exec.dat": replacement})

    rebuilt = EncryptedMalieLibUArchive.open(output, KAMINOYU_PROFILE)
    assert rebuilt.read_entry("data/exec.dat") == replacement
    assert rebuilt.read_entry("data/voice.dat") == original_voice
    rebuilt_voice = rebuilt._files["data/voice.dat"]
    rebuilt_voice_ciphertext = output.read_bytes()[
        rebuilt_voice.data_offset:rebuilt_voice.data_offset + _align(rebuilt_voice.size, 16)
    ]
    assert rebuilt_voice_ciphertext == original_voice_ciphertext
    assert path.read_bytes() == source_bytes


def test_kaminoyu_scanner_accepts_profile_validated_encrypted_libu(tmp_path: Path):
    root = tmp_path / "Kaminoyu"
    data_dir = root / "data"
    data_dir.mkdir(parents=True)
    archive_path = data_dir / "data1.dat"
    archive_path.write_bytes(build_encrypted_libu([
        ("exec.dat", b"script"),
        ("voice.dat", b"audio"),
    ]))

    result = MalieAdapter._archives_with_exec(root, ["data/data1.dat"])

    assert len(result) == 1
    relative, archive, exec_names = result[0]
    assert relative == "data/data1.dat"
    assert isinstance(archive, EncryptedMalieLibUArchive)
    assert exec_names == ["data/exec.dat"]
    assert archive.read_entry("data/exec.dat") == b"script"


@pytest.mark.parametrize("real_alignment", [0x400, 0x2000, 0x10000])
def test_data_alignment_is_inferred_when_key_matches_but_alignment_differs(tmp_path, real_alignment):
    files = [
        ("a.ogg", b"OggS" + bytes(range(256)) * 9),
        ("b.png", b"\x89PNG\r\n\x1a\n" + b"\x01" * 3000),
        ("exec.dat", b"EXEC-PAYLOAD" * 400),
    ]
    blob = build_encrypted_libp(files, alignment=real_alignment)
    path = tmp_path / "data1.dat"
    path.write_bytes(blob)
    archive = EncryptedMalieArchive.open(path, KAMINOYU_PROFILE)
    assert archive.profile.alignment == real_alignment
    assert archive.read_entry("exec.dat") == files[2][1]
    assert archive.read_entry("a.ogg") == files[0][1]
    assert archive.alignment_inferred is (real_alignment != KAMINOYU_PROFILE.alignment)


def test_wrong_key_still_fails_fast(tmp_path):
    path = tmp_path / "junk.dat"
    path.write_bytes(bytes(range(256)) * 16)
    with pytest.raises(MalieArchiveError, match="did not decrypt to a Malie LIBP signature"):
        EncryptedMalieArchive.open(path, KAMINOYU_PROFILE)


def test_failure_message_reports_layout_numbers(tmp_path):
    blob = bytearray(build_encrypted_libp([("a.ogg", b"OggS" + b"\0" * 5000), ("b.ogg", b"OggS" + b"\0" * 5000)]))
    path = tmp_path / "cut.dat"
    path.write_bytes(bytes(blob[: len(blob) // 2 // 16 * 16 + 16]))   # truncated archive
    with pytest.raises(MalieArchiveError) as caught:
        EncryptedMalieArchive.open(path, KAMINOYU_PROFILE)
    text = str(caught.value)
    assert "Layout:" in text and "past EOF" in text and "data base" in text
