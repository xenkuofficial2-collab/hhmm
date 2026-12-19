from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from kotobridge.engines.xp3 import XP3_MAGIC, Xp3Archive, Xp3ArchiveError
from kotobridge.engines.kag import KagAdapter
from kotobridge.engines import detect_engine


def build_xp3(
    files: list[tuple[str, bytes, bool, bool]],
    *,
    compressed_index: bool = False,
) -> bytes:
    output = bytearray(XP3_MAGIC + bytes(8))
    records: list[bytes] = []
    for name, payload, compress_segment, encrypted in files:
        packed = zlib.compress(payload) if compress_segment else payload
        segment_offset = len(output)
        output.extend(packed)

        encoded_name = name.encode("utf-16le")
        info = struct.pack(
            "<IQQH",
            0x80000000 if encrypted else 0,
            len(payload),
            len(packed),
            len(encoded_name) // 2,
        ) + encoded_name
        segment = struct.pack(
            "<iQQQ",
            1 if compress_segment else 0,
            segment_offset,
            len(payload),
            len(packed),
        )
        adlr = struct.pack("<I", zlib.adler32(payload) & 0xFFFFFFFF)
        sections = (
            struct.pack("<4sQ", b"info", len(info)) + info
            + struct.pack("<4sQ", b"segm", len(segment)) + segment
            + struct.pack("<4sQ", b"adlr", len(adlr)) + adlr
        )
        records.append(struct.pack("<4sQ", b"File", len(sections)) + sections)

    index_data = b"".join(records)
    index_offset = len(output)
    if compressed_index:
        packed_index = zlib.compress(index_data)
        output.extend(b"\x01")
        output.extend(struct.pack("<QQ", len(packed_index), len(index_data)))
        output.extend(packed_index)
    else:
        output.extend(b"\x00")
        output.extend(struct.pack("<Q", len(index_data)))
        output.extend(index_data)

    struct.pack_into("<Q", output, len(XP3_MAGIC), index_offset)
    return bytes(output)


def test_xp3_reads_plain_and_zlib_compressed_indexes_and_segments(tmp_path: Path):
    script = b"#Alice\n[bg storage=\"room.jpg\"]\xe3\x81\x93\xe3\x82\x93\xe3\x81\xab\xe3\x81\xa1\xe3\x81\xaf[r]\n"
    voice = b"voice payload stays packed"
    path = tmp_path / "data.xp3"
    path.write_bytes(build_xp3([
        ("scenario/start.ks", script, True, False),
        ("voice/line.ogg", voice, False, False),
    ], compressed_index=True))

    archive = Xp3Archive.open(path)

    assert archive.files == ("scenario/start.ks", "voice/line.ogg")
    assert archive.script_entries() == ["scenario/start.ks"]
    assert archive.read_entry("SCENARIO/START.KS") == script
    assert archive.read_entry("voice/line.ogg") == voice


def test_xp3_rebuild_appends_script_and_preserves_unchanged_payload_bytes(tmp_path: Path):
    original_script = ("#Alice\nこんにちは[r]\n").encode("utf-8")
    original_voice = b"audio bytes must remain unchanged"
    path = tmp_path / "original.xp3"
    path.write_bytes(build_xp3([
        ("scenario/start.ks", original_script, True, False),
        ("voice/line.ogg", original_voice, False, False),
    ], compressed_index=True))
    archive = Xp3Archive.open(path)
    voice_entry = next(item for item in archive.entries if item.name == "voice/line.ogg")
    voice_segment = voice_entry.segments[0]
    original_bytes = path.read_bytes()
    untouched_payload = original_bytes[
        voice_segment.offset:voice_segment.offset + voice_segment.packed_size
    ]

    replacement = b"#Alice\nHello![r]\n"
    output = tmp_path / "patched.xp3"
    archive.write_rebuilt(output, {"scenario/start.ks": replacement})

    rebuilt = Xp3Archive.open(output)
    assert rebuilt.read_entry("scenario/start.ks") == replacement
    assert rebuilt.read_entry("voice/line.ogg") == original_voice
    new_voice = next(item for item in rebuilt.entries if item.name == "voice/line.ogg")
    new_segment = new_voice.segments[0]
    assert output.read_bytes()[
        new_segment.offset:new_segment.offset + new_segment.packed_size
    ] == untouched_payload
    assert path.read_bytes() == original_bytes


def test_xp3_refuses_encrypted_entries_and_unsafe_paths(tmp_path: Path):
    encrypted_path = tmp_path / "encrypted.xp3"
    encrypted_path.write_bytes(build_xp3([
        ("scenario/start.ks", b"encrypted", False, True),
    ]))
    with pytest.raises(Xp3ArchiveError, match="encryption or unsupported flags"):
        Xp3Archive.open(encrypted_path).read_entry("scenario/start.ks")

    unsafe_path = tmp_path / "unsafe.xp3"
    unsafe_path.write_bytes(build_xp3([
        ("../outside.ks", b"not safe", False, False),
    ]))
    with pytest.raises(Xp3ArchiveError, match="Unsafe path"):
        Xp3Archive.open(unsafe_path)


def test_kag_adapter_extracts_and_patches_ks_entries_inside_xp3(tmp_path: Path):
    root = tmp_path / "game"
    root.mkdir()
    original_script = ("#Alice\nこんにちは[r]\n").encode("utf-8")
    original_voice = b"voice resource"
    archive_path = root / "data.xp3"
    archive_path.write_bytes(build_xp3([
        ("scenario/start.ks", original_script, True, False),
        ("voice/line.ogg", original_voice, False, False),
    ]))
    original_archive = archive_path.read_bytes()

    assert KagAdapter.detect(root)
    detected = detect_engine(root)
    assert isinstance(detected, KagAdapter)
    adapter = KagAdapter()
    entries = adapter.extract(root)
    assert len(entries) == 1
    assert entries[0].source == "\u3053\u3093\u306b\u3061\u306f[r]"
    assert entries[0].locator[:3] == ["kag-xp3-line", "data.xp3", "scenario/start.ks"]
    entries[0].target = "Hello![r]"

    staging = tmp_path / "patch-stage"
    written = adapter.export_patch_files(root, staging, entries, "EN-US")

    assert written == ["data.xp3"]
    patched = Xp3Archive.open(staging / "data.xp3")
    assert patched.read_entry("scenario/start.ks") == b"#Alice\nHello![r]\n"
    assert patched.read_entry("voice/line.ogg") == original_voice
    assert archive_path.read_bytes() == original_archive
