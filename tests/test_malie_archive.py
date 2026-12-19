from __future__ import annotations

import struct
from pathlib import Path

import pytest

from kotobridge.engines.malie_archive import MalieArchive, MalieArchiveError


def build_lib(files: list[tuple[str, bytes]], *, reserved: bytes = b"\0" * 12) -> bytes:
    assert len(files) <= 0x7FFF
    header = bytearray(16)
    header[:4] = b"LIB\0"
    header[4:8] = b"\x12\x34\x56\x78"
    struct.pack_into("<h", header, 8, len(files))
    header[10:16] = reserved[:6]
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
    struct.pack_into("<i", header, 4, 0x11223344)
    struct.pack_into("<i", header, 8, len(files))
    struct.pack_into("<i", header, 12, 0x55667788)
    data_offset = 16 + len(files) * 0x50
    records = bytearray()
    payload = bytearray()
    for name, data in files:
        encoded = name.encode("utf-16le")
        assert len(encoded) <= 0x44
        record = bytearray(0x50)
        record[:len(encoded)] = encoded
        struct.pack_into("<I", record, 0x44, len(data))
        struct.pack_into("<q", record, 0x48, data_offset + len(payload))
        records.extend(record)
        payload.extend(data)
    return bytes(header + records + payload)


def build_nested_lib(inner: bytes, *, fmt: str = "LIB") -> bytes:
    if fmt == "LIB":
        return build_lib([("system", inner), ("readme.txt", b"keep me")])
    return build_libu([("system", inner), ("readme.txt", b"keep me")])


@pytest.mark.parametrize(
    ("builder", "signature"),
    [(build_lib, "LIB"), (build_libu, "LIBU")],
)
def test_reads_flat_archive_and_finds_exec(tmp_path: Path, builder, signature: str):
    exec_bytes = b"EXEC source data"
    archive_path = tmp_path / "data.lib"
    archive_path.write_bytes(builder([("exec.dat", exec_bytes), ("exec1.dat", b"second script chunk"), ("voice.dat", b"voice")]))
    archive = MalieArchive.open(archive_path)

    assert archive.format == signature
    assert archive.files == ("exec.dat", "exec1.dat", "voice.dat")
    assert archive.exec_entries() == ["exec.dat", "exec1.dat"]
    assert archive.read_entry("EXEC.DAT") == exec_bytes


@pytest.mark.parametrize(
    ("builder", "signature"),
    [(build_lib, "LIB"), (build_libu, "LIBU")],
)
def test_rebuild_replaces_only_target_entry_and_preserves_other_bytes(
    tmp_path: Path, builder, signature: str
):
    exec_bytes = b"EXEC source data"
    archive_path = tmp_path / "original.lib"
    archive_path.write_bytes(builder([("exec.dat", exec_bytes), ("voice.dat", b"untouched voice")]))
    archive = MalieArchive.open(archive_path)
    output = tmp_path / "patched.lib"

    archive.write_rebuilt(output, {"exec.dat": b"translated EXEC data that is longer"})

    rebuilt = MalieArchive.open(output)
    assert rebuilt.format == signature
    assert rebuilt.read_entry("exec.dat") == b"translated EXEC data that is longer"
    assert rebuilt.read_entry("voice.dat") == b"untouched voice"
    assert archive_path.read_bytes() != output.read_bytes()


@pytest.mark.parametrize(
    ("builder", "signature"),
    [(build_nested_lib, "LIB"), (lambda data: build_nested_lib(data, fmt="LIBU"), "LIBU")],
)
def test_rebuild_supports_nested_directory_resources(tmp_path: Path, builder, signature: str):
    inner = build_lib([("exec.dat", b"nested EXEC"), ("config.ini", b"keep")])
    archive_path = tmp_path / "nested.lib"
    archive_path.write_bytes(builder(inner))
    archive = MalieArchive.open(archive_path)

    assert archive.format == signature
    assert "system/exec.dat" in archive.files
    assert archive.read_entry("system/exec.dat") == b"nested EXEC"

    output = tmp_path / "nested-patched.lib"
    archive.write_rebuilt(output, {"system/exec.dat": b"nested translated EXEC"})
    rebuilt = MalieArchive.open(output)
    assert rebuilt.read_entry("system/exec.dat") == b"nested translated EXEC"
    assert rebuilt.read_entry("system/config.ini") == b"keep"


def test_rejects_path_traversal_in_index(tmp_path: Path):
    malformed = bytearray(build_lib([("safe.dat", b"safe")]))
    malformed[16:16 + len(b"../evil")] = b"../evil"
    path = tmp_path / "bad.lib"
    path.write_bytes(malformed)

    with pytest.raises(MalieArchiveError, match="Unsafe name"):
        MalieArchive.open(path)


def test_rejects_out_of_bounds_entry_offset(tmp_path: Path):
    malformed = bytearray(build_lib([("exec.dat", b"data")]))
    struct.pack_into("<I", malformed, 16 + 0x28, 0xFFFFFF00)
    path = tmp_path / "bad.lib"
    path.write_bytes(malformed)

    with pytest.raises(MalieArchiveError, match="outside"):
        MalieArchive.open(path)


def test_rejects_encrypted_libp_instead_of_misreading_it(tmp_path: Path):
    path = tmp_path / "encrypted.lib"
    path.write_bytes(b"LIBP" + b"\0" * 100)

    with pytest.raises(MalieArchiveError, match="encrypted LIBP"):
        MalieArchive.open(path)


def build_lib_with_gaps() -> bytes:
    header = bytearray(16)
    header[:4] = b"LIB\0"
    struct.pack_into("<h", header, 8, 2)
    index_end = 16 + 2 * 0x30

    first = b"EXEC source"
    second = b"unchanged voice asset"
    gap_one = b"\xAA\xBB\xCC"
    gap_two = b"\x11\x22\x33\x44\x55"
    trailer = b"unindexed trailing bytes"

    first_offset = index_end + len(gap_one)
    second_offset = first_offset + len(first) + len(gap_two)

    records = bytearray()
    for name, data, offset in (
        ("exec.dat", first, first_offset),
        ("voice.dat", second, second_offset),
    ):
        record = bytearray(0x30)
        encoded = name.encode("ascii")
        record[:len(encoded)] = encoded
        struct.pack_into("<I", record, 0x24, len(data))
        struct.pack_into("<I", record, 0x28, offset)
        records.extend(record)

    return bytes(
        header + records + gap_one + first + gap_two + second + trailer
    )


def test_no_change_archive_rebuild_is_byte_identical_and_preserves_padding(tmp_path: Path):
    original = build_lib_with_gaps()
    source = tmp_path / "gapped.lib"
    source.write_bytes(original)

    archive = MalieArchive.open(source)
    output = tmp_path / "gapped-roundtrip.lib"
    archive.write_rebuilt(output, {"exec.dat": b"EXEC source"})

    assert output.read_bytes() == original


def test_archive_writer_refuses_to_overwrite_existing_output(tmp_path: Path):
    source = tmp_path / "source.lib"
    source.write_bytes(build_lib([("exec.dat", b"source")]))
    archive = MalieArchive.open(source)
    output = tmp_path / "existing.lib"
    output.write_bytes(b"keep existing output")

    with pytest.raises(FileExistsError, match="already exists"):
        archive.write_rebuilt(output, {"exec.dat": b"translated"})

    assert output.read_bytes() == b"keep existing output"
    assert source.read_bytes() == build_lib([("exec.dat", b"source")])


def test_archive_rejects_duplicate_case_insensitive_entry_paths(tmp_path: Path):
    path = tmp_path / "duplicate.lib"
    path.write_bytes(build_lib([("voice.dat", b"a"), ("VOICE.DAT", b"b")]))

    with pytest.raises(MalieArchiveError, match="Duplicate Malie archive entry path"):
        MalieArchive.open(path)
