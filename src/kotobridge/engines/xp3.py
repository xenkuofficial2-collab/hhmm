from __future__ import annotations

import os
import shutil
import struct
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO


XP3_MAGIC = b"XP3\r\n \n\x1a\x8bg\x01"
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_INDEX_BYTES = 256 * 1024 * 1024
MAX_ENTRIES = 100_000
MAX_ENTRY_BYTES = 512 * 1024 * 1024


class Xp3ArchiveError(ValueError):
    """A malformed or unsupported XP3 archive."""


@dataclass(slots=True)
class Xp3Segment:
    compressed: bool
    offset: int
    size: int
    packed_size: int


@dataclass(slots=True)
class Xp3Entry:
    name: str
    flags: int
    unpacked_size: int
    packed_size: int
    segments: list[Xp3Segment]
    raw_record: bytes


class Xp3Archive:
    """Reader and append-only writer for standard KiriKiri XP3 archives.

    This implementation supports a plain or zlib-compressed XP3 index and
    plain/zlib-compressed file segments. It deliberately refuses encrypted
    entries and continuation-index layouts whose key/variant behavior has not
    been validated. Unchanged archive payloads are copied byte-for-byte.
    """

    def __init__(self, path: Path, entries: list[Xp3Entry], file_size: int):
        self.path = path.expanduser().resolve()
        self.entries = entries
        self.file_size = file_size
        self._by_name = {entry.name.casefold(): entry for entry in entries}

    @staticmethod
    def _safe_name(name: str) -> str:
        normalized = name.replace("\\", "/")
        posix = PurePosixPath(normalized)
        windows = PureWindowsPath(normalized)
        if (
            not normalized
            or "\0" in normalized
            or posix.is_absolute()
            or windows.is_absolute()
            or windows.drive
            or posix.as_posix() != normalized
            or any(part in ("", ".", "..") for part in posix.parts)
            or any(":" in part for part in posix.parts)
        ):
            raise Xp3ArchiveError(f"Unsafe path in XP3 index: {name!r}.")
        return normalized

    @staticmethod
    def _read_exact(stream: BinaryIO, size: int, label: str) -> bytes:
        data = stream.read(size)
        if len(data) != size:
            raise Xp3ArchiveError(f"Truncated XP3 {label}.")
        return data

    @staticmethod
    def _decompress(data: bytes, expected_size: int, label: str) -> bytes:
        if expected_size < 0 or expected_size > MAX_INDEX_BYTES:
            raise Xp3ArchiveError(f"XP3 {label} exceeds the index safety limit.")
        try:
            decoder = zlib.decompressobj()
            result = decoder.decompress(data, expected_size + 1)
            if len(result) > expected_size or decoder.unconsumed_tail:
                raise Xp3ArchiveError(f"XP3 {label} expands beyond its declared size.")
            result += decoder.flush()
        except zlib.error as exc:
            raise Xp3ArchiveError(f"Could not decompress XP3 {label}: {exc}") from exc
        if len(result) != expected_size or not decoder.eof or decoder.unused_data:
            raise Xp3ArchiveError(f"XP3 {label} does not match its declared unpacked size.")
        return result

    @classmethod
    def open(cls, path: Path) -> "Xp3Archive":
        source = path.expanduser().resolve()
        if not source.is_file() or source.is_symlink():
            raise Xp3ArchiveError("An XP3 archive must be a regular, non-linked file.")
        file_size = source.stat().st_size
        if file_size < 0x20 or file_size > MAX_ARCHIVE_BYTES:
            raise Xp3ArchiveError("The XP3 archive size is outside the supported range.")

        with source.open("rb") as stream:
            if cls._read_exact(stream, len(XP3_MAGIC), "signature") != XP3_MAGIC:
                raise Xp3ArchiveError("The file does not have a standard XP3 signature.")
            directory_offset = struct.unpack("<Q", cls._read_exact(stream, 8, "index pointer"))[0]
            if directory_offset < 0x13 or directory_offset >= file_size:
                raise Xp3ArchiveError("The XP3 index pointer is outside the archive.")

            stream.seek(directory_offset)
            header_type = cls._read_exact(stream, 1, "index header")[0]
            if header_type == 0:
                index_size = struct.unpack("<Q", cls._read_exact(stream, 8, "index size"))[0]
                if index_size > MAX_INDEX_BYTES or directory_offset + 9 + index_size > file_size:
                    raise Xp3ArchiveError("The XP3 index exceeds the supported size or archive bounds.")
                index_data = cls._read_exact(stream, index_size, "index")
            elif header_type == 1:
                packed_size, index_size = struct.unpack(
                    "<QQ", cls._read_exact(stream, 16, "compressed index sizes")
                )
                if (
                    packed_size > MAX_INDEX_BYTES
                    or index_size > MAX_INDEX_BYTES
                    or directory_offset + 17 + packed_size > file_size
                ):
                    raise Xp3ArchiveError("The compressed XP3 index exceeds the supported size or archive bounds.")
                packed_index = cls._read_exact(stream, packed_size, "compressed index")
                index_data = cls._decompress(packed_index, index_size, "index")
            elif header_type == 0x80:
                raise Xp3ArchiveError(
                    "This XP3 uses a continuation index chain, which is not yet supported safely."
                )
            else:
                raise Xp3ArchiveError(f"Unknown XP3 index header type: 0x{header_type:02x}.")

        entries: list[Xp3Entry] = []
        seen: set[str] = set()
        cursor = 0
        while cursor < len(index_data):
            if len(index_data) - cursor < 12:
                raise Xp3ArchiveError("The XP3 index ends in a truncated record header.")
            signature = index_data[cursor:cursor + 4]
            record_size = struct.unpack_from("<Q", index_data, cursor + 4)[0]
            record_end = cursor + 12 + record_size
            if record_end > len(index_data):
                raise Xp3ArchiveError("An XP3 index record exceeds the index boundary.")
            raw_record = index_data[cursor:record_end]
            if signature == b"File":
                entry = cls._parse_file_record(raw_record, file_size)
                if entry is not None:
                    key = entry.name.casefold()
                    if key in seen:
                        raise Xp3ArchiveError(
                            f"Duplicate XP3 entry path (case-insensitive): {entry.name!r}."
                        )
                    seen.add(key)
                    if len(entries) >= MAX_ENTRIES:
                        raise Xp3ArchiveError("The XP3 archive contains too many file records.")
                    entries.append(entry)
            cursor = record_end

        if not entries:
            raise Xp3ArchiveError("The XP3 index contains no valid file records.")
        return cls(source, entries, file_size)

    @classmethod
    def _parse_file_record(cls, raw_record: bytes, file_size: int) -> Xp3Entry | None:
        record_size = struct.unpack_from("<Q", raw_record, 4)[0]
        record_end = 12 + record_size
        cursor = 12
        name: str | None = None
        flags = 0
        unpacked_size = -1
        packed_size = -1
        segments: list[Xp3Segment] = []

        while cursor < record_end:
            if record_end - cursor < 12:
                raise Xp3ArchiveError("An XP3 file record has a truncated section header.")
            section_id = raw_record[cursor:cursor + 4]
            section_size = struct.unpack_from("<Q", raw_record, cursor + 4)[0]
            section_start = cursor + 12
            section_end = section_start + section_size
            if section_end > record_end:
                raise Xp3ArchiveError("An XP3 file section exceeds its record boundary.")
            section = raw_record[section_start:section_end]

            if section_id == b"info":
                if len(section) < 22:
                    raise Xp3ArchiveError("An XP3 info section is too short.")
                flags, unpacked_size, packed_size, name_units = struct.unpack_from("<IQQH", section, 0)
                name_bytes = name_units * 2
                if name_units > 0x400 or 22 + name_bytes > len(section):
                    raise Xp3ArchiveError("An XP3 filename length exceeds its info section.")
                try:
                    decoded = section[22:22 + name_bytes].decode("utf-16le", errors="strict")
                except UnicodeDecodeError as exc:
                    raise Xp3ArchiveError("An XP3 filename is not valid UTF-16LE.") from exc
                name = cls._safe_name(decoded)
            elif section_id == b"segm":
                if section_size == 0 or section_size % 0x1C:
                    raise Xp3ArchiveError("An XP3 segment table has an invalid length.")
                for offset in range(0, len(section), 0x1C):
                    compressed_flag, data_offset, size, packed = struct.unpack_from("<iQQQ", section, offset)
                    if compressed_flag not in (0, 1):
                        raise Xp3ArchiveError("An XP3 segment has an unknown compression flag.")
                    if data_offset > file_size or packed > file_size - data_offset:
                        raise Xp3ArchiveError("An XP3 file segment extends beyond the archive.")
                    segments.append(Xp3Segment(bool(compressed_flag), data_offset, size, packed))
            cursor = section_end

        if name is None or unpacked_size < 0 or packed_size < 0 or not segments:
            return None
        if unpacked_size > MAX_ENTRY_BYTES or packed_size > MAX_ARCHIVE_BYTES:
            raise Xp3ArchiveError(f"XP3 entry {name!r} exceeds the supported size.")
        if sum(segment.size for segment in segments) != unpacked_size:
            raise Xp3ArchiveError(f"XP3 entry {name!r} has an inconsistent unpacked segment length.")
        if sum(segment.packed_size for segment in segments) != packed_size:
            raise Xp3ArchiveError(f"XP3 entry {name!r} has an inconsistent packed segment length.")
        return Xp3Entry(name, flags, unpacked_size, packed_size, segments, raw_record)

    @property
    def files(self) -> tuple[str, ...]:
        return tuple(entry.name for entry in self.entries)

    def script_entries(self, extension: str = ".ks") -> list[str]:
        wanted = extension.casefold()
        return [entry.name for entry in self.entries if Path(entry.name).suffix.casefold() == wanted]

    def read_entry(self, name: str, *, max_bytes: int = MAX_ENTRY_BYTES) -> bytes:
        entry = self._by_name.get(name.casefold())
        if entry is None:
            raise FileNotFoundError(f"XP3 archive entry not found: {name}")
        if entry.flags:
            raise Xp3ArchiveError(
                f"XP3 entry {entry.name!r} has encryption or unsupported flags (0x{entry.flags:08x}). "
                "This build does not guess game-specific archive behavior."
            )
        if entry.unpacked_size > max_bytes:
            raise Xp3ArchiveError(f"XP3 entry {entry.name!r} exceeds the extraction limit.")

        output = bytearray()
        with self.path.open("rb") as stream:
            for segment in entry.segments:
                stream.seek(segment.offset)
                packed = self._read_exact(stream, segment.packed_size, entry.name)
                if segment.compressed:
                    data = self._decompress_entry(packed, segment.size, entry.name)
                else:
                    if segment.packed_size != segment.size:
                        raise Xp3ArchiveError(f"XP3 entry {entry.name!r} has an invalid uncompressed segment.")
                    data = packed
                output.extend(data)
                if len(output) > max_bytes:
                    raise Xp3ArchiveError(f"XP3 entry {entry.name!r} exceeded the extraction limit.")
        if len(output) != entry.unpacked_size:
            raise Xp3ArchiveError(f"XP3 entry {entry.name!r} did not match its declared unpacked size.")
        return bytes(output)

    @staticmethod
    def _decompress_entry(data: bytes, expected_size: int, name: str) -> bytes:
        if expected_size < 0 or expected_size > MAX_ENTRY_BYTES:
            raise Xp3ArchiveError(f"XP3 entry {name!r} exceeds the decompression safety limit.")
        try:
            decoder = zlib.decompressobj()
            result = decoder.decompress(data, expected_size + 1)
            if len(result) > expected_size or decoder.unconsumed_tail:
                raise Xp3ArchiveError(f"XP3 entry {name!r} expands beyond its declared size.")
            result += decoder.flush()
        except zlib.error as exc:
            raise Xp3ArchiveError(f"Could not decompress XP3 entry {name!r}: {exc}") from exc
        if len(result) != expected_size or not decoder.eof or decoder.unused_data:
            raise Xp3ArchiveError(f"XP3 entry {name!r} does not match its declared unpacked size.")
        return result

    @staticmethod
    def _section(section_id: bytes, data: bytes) -> bytes:
        return struct.pack("<4sQ", section_id, len(data)) + data

    @classmethod
    def _make_file_record(cls, name: str, payload: bytes, offset: int) -> bytes:
        encoded = name.encode("utf-16le", errors="strict")
        if len(encoded) // 2 > 0x400:
            raise Xp3ArchiveError(f"XP3 entry name {name!r} is too long.")
        info = struct.pack("<IQQH", 0, len(payload), len(payload), len(encoded) // 2) + encoded
        segment = struct.pack("<iQQQ", 0, offset, len(payload), len(payload))
        adlr = struct.pack("<I", zlib.adler32(payload) & 0xFFFFFFFF)
        sections = (
            cls._section(b"info", info)
            + cls._section(b"segm", segment)
            + cls._section(b"adlr", adlr)
        )
        return struct.pack("<4sQ", b"File", len(sections)) + sections

    def write_rebuilt(self, output: Path, replacements: dict[str, bytes]) -> None:
        """Append replacement script payloads and write a new, validated XP3 index."""
        target = output.expanduser().resolve()
        if target == self.path:
            raise Xp3ArchiveError("XP3 rebuilding never overwrites the source archive.")
        if target.exists():
            raise FileExistsError(f"XP3 output already exists: {target}")

        normalized: dict[str, bytes] = {}
        for name, data in replacements.items():
            key = name.casefold()
            if key not in self._by_name:
                raise FileNotFoundError(f"XP3 archive entry not found: {name}")
            entry = self._by_name[key]
            if entry.flags:
                raise Xp3ArchiveError(
                    f"Cannot replace XP3 entry {entry.name!r} with encryption or unsupported flags "
                    f"(0x{entry.flags:08x})."
                )
            if not isinstance(data, bytes) or len(data) > MAX_ENTRY_BYTES:
                raise Xp3ArchiveError(f"Replacement data for XP3 entry {name!r} is invalid or too large.")
            normalized[key] = data
        if not normalized:
            raise Xp3ArchiveError("No XP3 entries were selected for replacement.")

        target.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with self.path.open("rb") as source:
                with tempfile.NamedTemporaryFile(
                    mode="w+b",
                    prefix=f".{target.name}.kotobridge-",
                    suffix=".tmp",
                    dir=target.parent,
                    delete=False,
                ) as destination:
                    temporary_path = Path(destination.name)
                    source.seek(0)
                    remaining = self.file_size
                    while remaining:
                        chunk = source.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise Xp3ArchiveError("The XP3 source was truncated while copying.")
                        destination.write(chunk)
                        remaining -= len(chunk)

                    records: list[bytes] = []
                    for entry in self.entries:
                        replacement = normalized.get(entry.name.casefold())
                        if replacement is None:
                            records.append(entry.raw_record)
                            continue
                        payload_offset = destination.tell()
                        destination.write(replacement)
                        records.append(self._make_file_record(entry.name, replacement, payload_offset))

                    index_offset = destination.tell()
                    index_data = b"".join(records)
                    if len(index_data) > MAX_INDEX_BYTES:
                        raise Xp3ArchiveError("The rebuilt XP3 index exceeds the supported size.")
                    destination.write(b"\0" + struct.pack("<Q", len(index_data)) + index_data)
                    destination.seek(len(XP3_MAGIC))
                    destination.write(struct.pack("<Q", index_offset))
                    destination.flush()
                    os.fsync(destination.fileno())

            rebuilt = Xp3Archive.open(temporary_path)
            if set(name.casefold() for name in rebuilt.files) != set(self._by_name):
                raise Xp3ArchiveError("The rebuilt XP3 archive entry list changed unexpectedly.")
            for key, expected in normalized.items():
                if rebuilt.read_entry(key) != expected:
                    raise Xp3ArchiveError(f"The rebuilt XP3 entry did not preserve replacement bytes: {key!r}.")

            try:
                with target.open("xb"):
                    pass
            except FileExistsError:
                raise FileExistsError(f"XP3 output already exists: {target}") from None
            try:
                os.replace(temporary_path, target)
                temporary_path = None
            except Exception:
                target.unlink(missing_ok=True)
                raise
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
