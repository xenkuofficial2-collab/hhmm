from __future__ import annotations

import os
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from kotobridge.engines.malie_bulk import decrypt_range as _bulk_decrypt, encrypt_range as _bulk_encrypt
from kotobridge.engines.malie_cipher import MalieProfile, decrypt_malie_block, encrypt_malie_block, validate_malie_profile


MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_DIRECTORY_ENTRIES = 100_000
MAX_NESTING_DEPTH = 32
MAX_EXEC_BYTES = 512 * 1024 * 1024


class MalieArchiveError(ValueError):
    """A malformed or unsupported Malie resource archive."""


@dataclass(slots=True)
class _ArchiveEntry:
    name: str
    internal_path: str
    record: bytes
    data_offset: int = 0
    size: int = 0
    child: "_ArchiveDirectory | None" = None


@dataclass(slots=True)
class _ArchiveDirectory:
    format: str
    base_offset: int
    size: int
    header: bytes
    entries: list[_ArchiveEntry] = field(default_factory=list)
    max_used_end: int = 0


class MalieArchive:
    """Reader/rebuilder for unencrypted Malie LIB and LIBU containers.

    LIBP is deliberately not handled here. It requires an encryption profile
    and block decryption/re-encryption rather than the plain directory layout.
    """

    def __init__(self, path: Path, root: _ArchiveDirectory):
        self.path = path.expanduser().resolve()
        self.root = root
        self.format = root.format
        self._files: dict[str, _ArchiveEntry] = {}
        for entry in self._walk_files(root):
            key = entry.internal_path.casefold()
            if key in self._files:
                raise MalieArchiveError(
                    f"Duplicate Malie archive entry path (case-insensitive): {entry.internal_path!r}."
                )
            self._files[key] = entry

    @classmethod
    def open(cls, path: Path) -> "MalieArchive":
        source = path.expanduser().resolve()
        if not source.is_file() or source.is_symlink():
            raise MalieArchiveError("A Malie archive must be a regular, non-linked file.")
        size = source.stat().st_size
        if size < 16 or size > MAX_ARCHIVE_BYTES:
            raise MalieArchiveError("The archive size is outside the supported 16-byte to 2-GiB range.")

        with source.open("rb") as stream:
            root = cls._parse_directory(stream, 0, size, "", 0, set())
        if root is None:
            with source.open("rb") as stream:
                signature = stream.read(4)
            if signature == b"LIBP":
                raise MalieArchiveError(
                    "This is an encrypted LIBP archive. The encrypted container reader is not enabled for this build."
                )
            raise MalieArchiveError("The file is not a valid unencrypted Malie LIB or LIBU archive.")
        return cls(source, root)

    @staticmethod
    def _read_at(stream: BinaryIO, offset: int, size: int, label: str) -> bytes:
        if offset < 0 or size < 0:
            raise MalieArchiveError(f"Negative {label} offset or size.")
        stream.seek(offset)
        data = stream.read(size)
        if len(data) != size:
            raise MalieArchiveError(f"Truncated Malie archive {label}.")
        return data

    @staticmethod
    def _decode_lib_name(raw: bytes) -> str:
        raw = raw.split(b"\0", 1)[0]
        if not raw:
            raise MalieArchiveError("A Malie LIB index entry has an empty name.")
        for encoding in ("cp932", "utf-8"):
            try:
                value = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            value = raw.decode("cp932", errors="strict")
        return MalieArchive._validate_leaf_name(value)

    @staticmethod
    def _decode_libu_name(raw: bytes) -> str:
        if len(raw) != 0x44:
            raise MalieArchiveError("A Malie LIBU name record has an invalid length.")
        end = next((index for index in range(0, len(raw), 2) if raw[index:index + 2] == b"\0\0"), len(raw))
        value = raw[:end].decode("utf-16le", errors="strict")
        return MalieArchive._validate_leaf_name(value)

    @staticmethod
    def _validate_leaf_name(name: str) -> str:
        if (
            not name
            or name in (".", "..")
            or "/" in name
            or "\\" in name
            or "\0" in name
            or name.startswith(("/", "\\"))
        ):
            raise MalieArchiveError(f"Unsafe name in Malie archive index: {name!r}.")
        return name

    @classmethod
    def _parse_directory(
        cls,
        stream: BinaryIO,
        base: int,
        size: int,
        prefix: str,
        depth: int,
        visited: set[tuple[int, int]],
    ) -> _ArchiveDirectory | None:
        if depth > MAX_NESTING_DEPTH or size < 16:
            return None
        key = (base, size)
        if key in visited:
            raise MalieArchiveError("A Malie archive contains a recursive directory reference.")
        visited.add(key)
        try:
            if base < 0 or size < 16 or base + size > stream.seek(0, 2):
                return None
            header = cls._read_at(stream, base, 16, "directory header")
            signature = header[:4]
            if signature == b"LIB\0":
                fmt = "LIB"
                count = struct.unpack_from("<h", header, 8)[0]
                record_size = 0x30
            elif signature == b"LIBU":
                fmt = "LIBU"
                count = struct.unpack_from("<i", header, 8)[0]
                record_size = 0x50
            else:
                return None

            if count <= 0 or count > MAX_DIRECTORY_ENTRIES:
                return None
            index_size = count * record_size
            index_start = base + 0x10
            data_start = index_start + index_size
            archive_end = base + size
            if data_start > archive_end:
                return None

            index_data = cls._read_at(stream, index_start, index_size, f"{fmt} index")
            node = _ArchiveDirectory(fmt, base, size, header, max_used_end=data_start)

            for index in range(count):
                record = index_data[index * record_size:(index + 1) * record_size]
                if fmt == "LIB":
                    name = cls._decode_lib_name(record[:0x24])
                    entry_size = struct.unpack_from("<I", record, 0x24)[0]
                    relative_offset = struct.unpack_from("<I", record, 0x28)[0]
                else:
                    name = cls._decode_libu_name(record[:0x44])
                    entry_size = struct.unpack_from("<I", record, 0x44)[0]
                    relative_offset = struct.unpack_from("<q", record, 0x48)[0]

                if relative_offset < 0 or entry_size < 0:
                    raise MalieArchiveError(f"Invalid {fmt} offset/size for {name!r}.")
                absolute_offset = base + relative_offset
                internal_path = f"{prefix}/{name}" if prefix else name
                has_extension = "." in name

                child = None
                if not has_extension and absolute_offset >= data_start and absolute_offset + entry_size <= archive_end:
                    child = cls._parse_directory(
                        stream, absolute_offset, entry_size, internal_path, depth + 1, visited
                    )

                if child is not None:
                    node.entries.append(_ArchiveEntry(
                        name=name,
                        internal_path=internal_path,
                        record=record,
                        data_offset=absolute_offset,
                        size=entry_size,
                        child=child,
                    ))
                    node.max_used_end = max(node.max_used_end, absolute_offset + entry_size)
                    continue

                if absolute_offset < data_start or absolute_offset + entry_size > archive_end:
                    raise MalieArchiveError(
                        f"{fmt} entry {internal_path!r} points outside its containing archive."
                    )
                node.entries.append(_ArchiveEntry(
                    name=name,
                    internal_path=internal_path,
                    record=record,
                    data_offset=absolute_offset,
                    size=entry_size,
                ))
                node.max_used_end = max(node.max_used_end, absolute_offset + entry_size)

            return node
        finally:
            visited.discard(key)

    @staticmethod
    def _walk_files(directory: _ArchiveDirectory):
        for entry in directory.entries:
            if entry.child is not None:
                yield from MalieArchive._walk_files(entry.child)
            else:
                yield entry

    @property
    def files(self) -> tuple[str, ...]:
        return tuple(sorted(entry.internal_path for entry in self._files.values()))

    def exec_entries(self) -> list[str]:
        def is_exec_resource(name: str) -> bool:
            # Numbered script chunks such as exec1.dat and exec_01.dat are
            # common enough to recognize, without matching unrelated names
            # such as "execution" or "exec_notes.txt".
            stem = Path(name).stem.casefold()
            return (
                stem == "exec"
                or stem.startswith(("exec_", "exec-"))
                or (stem.startswith("exec") and stem[4:].isdigit())
            )

        return [
            entry.internal_path
            for entry in self._files.values()
            if is_exec_resource(entry.name)
        ]

    def read_entry(self, internal_path: str, *, max_bytes: int = MAX_EXEC_BYTES) -> bytes:
        entry = self._files.get(internal_path.casefold())
        if entry is None:
            raise FileNotFoundError(f"Malie archive entry not found: {internal_path}")
        if entry.size > max_bytes:
            raise MalieArchiveError(f"Malie archive entry {internal_path!r} exceeds the {max_bytes}-byte extraction limit.")
        with self.path.open("rb") as stream:
            return self._read_at(stream, entry.data_offset, entry.size, internal_path)

    def write_rebuilt(self, output: Path, replacements: dict[str, bytes]) -> None:
        """Rebuild a plain LIB/LIBU archive to a new, validated file."""
        target = output.expanduser().resolve()
        if target == self.path:
            raise MalieArchiveError("Malie archive rebuilding never overwrites the source archive.")
        if target.exists():
            raise FileExistsError(f"Malie archive output already exists: {target}")

        normalized: dict[str, bytes] = {}
        for name, data in replacements.items():
            key = name.casefold()
            if key not in self._files:
                raise FileNotFoundError(f"Malie archive entry not found: {name}")
            if not isinstance(data, bytes) or len(data) > MAX_EXEC_BYTES:
                raise MalieArchiveError(f"Replacement data for {name!r} is invalid or too large.")
            normalized[key] = data
        if not normalized:
            raise MalieArchiveError("No Malie archive entries were selected for replacement.")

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
                    self._write_directory(source, destination, self.root, normalized)
                    destination.flush()
                    os.fsync(destination.fileno())

            # Parse the staged archive from disk and verify every replaced
            # entry before it can be exposed to the patch builder.
            rebuilt = MalieArchive.open(temporary_path)
            if rebuilt.format != self.format:
                raise MalieArchiveError("The rebuilt Malie archive changed container format.")
            if set(rebuilt._files) != set(self._files):
                raise MalieArchiveError("The rebuilt Malie archive entry list changed unexpectedly.")
            for key, expected in normalized.items():
                actual = rebuilt.read_entry(key)
                if actual != expected:
                    raise MalieArchiveError(
                        f"The rebuilt Malie archive did not preserve replacement bytes for {key!r}."
                    )

            # Reserve the final path exclusively, so an existing file is
            # never silently overwritten by a concurrent process.
            try:
                with target.open("xb"):
                    pass
            except FileExistsError:
                raise FileExistsError(f"Malie archive output already exists: {target}") from None

            try:
                os.replace(temporary_path, target)
                temporary_path = None
            except Exception:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    @staticmethod
    def _copy_source_range(source: BinaryIO, destination: BinaryIO, start: int, length: int) -> None:
        if start < 0 or length < 0:
            raise MalieArchiveError("Invalid source range while rebuilding the Malie archive.")
        source.seek(start)
        remaining = length
        while remaining:
            chunk = source.read(min(1024 * 1024, remaining))
            if not chunk:
                raise MalieArchiveError("Truncated source data while rebuilding the Malie archive.")
            destination.write(chunk)
            remaining -= len(chunk)

    @classmethod
    def _write_directory(
        cls,
        source: BinaryIO,
        destination: BinaryIO,
        node: _ArchiveDirectory,
        replacements: dict[str, bytes],
    ) -> int:
        base = destination.tell()
        record_size = 0x30 if node.format == "LIB" else 0x50
        destination.write(node.header)
        index_start = destination.tell()
        destination.write(b"\0" * (record_size * len(node.entries)))

        archive_end = node.base_offset + node.size
        original_index_end = node.base_offset + 0x10 + record_size * len(node.entries)
        previous_original_end = original_index_end
        output_records: dict[int, bytes] = {}

        # Keep the original payload ordering and copy any padding/gap bytes
        # verbatim. Some game builds use aligned payload positions.
        ordered_entries = sorted(node.entries, key=lambda item: (item.data_offset, item.name.casefold()))
        for entry in ordered_entries:
            if entry.data_offset < previous_original_end:
                raise MalieArchiveError(
                    f"Overlapping Malie archive entries detected around {entry.internal_path!r}."
                )
            if entry.data_offset > archive_end or entry.size > archive_end - entry.data_offset:
                raise MalieArchiveError(
                    f"Malie archive entry {entry.internal_path!r} exceeds its containing directory."
                )

            gap = entry.data_offset - previous_original_end
            if gap:
                cls._copy_source_range(source, destination, previous_original_end, gap)

            relative_offset = destination.tell() - base
            if entry.child is not None:
                new_size = cls._write_directory(source, destination, entry.child, replacements)
            else:
                replacement = replacements.get(entry.internal_path.casefold())
                if replacement is None:
                    new_size = entry.size
                    cls._copy_source_range(source, destination, entry.data_offset, entry.size)
                else:
                    new_size = len(replacement)
                    destination.write(replacement)

            if new_size > 0xFFFFFFFF or relative_offset > 0xFFFFFFFFFFFFFFFF:
                raise MalieArchiveError("The rebuilt Malie archive exceeds its index size limits.")

            record = bytearray(entry.record)
            if node.format == "LIB":
                if relative_offset > 0xFFFFFFFF:
                    raise MalieArchiveError("A LIB archive offset exceeds its 32-bit format limit.")
                struct.pack_into("<I", record, 0x24, new_size)
                struct.pack_into("<I", record, 0x28, relative_offset)
            else:
                struct.pack_into("<I", record, 0x44, new_size)
                struct.pack_into("<q", record, 0x48, relative_offset)
            output_records[id(entry)] = bytes(record)
            previous_original_end = entry.data_offset + entry.size

        if previous_original_end < archive_end:
            cls._copy_source_range(
                source, destination, previous_original_end, archive_end - previous_original_end
            )

        end = destination.tell()
        if node.format == "LIB":
            if len(node.entries) > 0x7FFF:
                raise MalieArchiveError("A LIB directory exceeds its 16-bit entry-count limit.")
            header = bytearray(node.header)
            struct.pack_into("<h", header, 8, len(node.entries))
        else:
            header = bytearray(node.header)
            struct.pack_into("<i", header, 8, len(node.entries))

        destination.seek(base)
        destination.write(header)
        destination.seek(index_start)
        for entry in node.entries:
            destination.write(output_records[id(entry)])
        destination.seek(end)
        return end - base


@dataclass(slots=True)
class _EncryptedLibPEntry:
    name: str
    internal_path: str
    flags: int
    index_record_index: int
    offset_index: int
    size: int
    data_offset: int = 0
    child: "_EncryptedLibPDirectory | None" = None


@dataclass(slots=True)
class _EncryptedLibPDirectory:
    entries: list[_EncryptedLibPEntry] = field(default_factory=list)


class EncryptedMalieArchive:
    """Validated reader and rebuild writer for profile-encrypted Malie LIBP archives.

    The directory index and offset table are decrypted on demand. File payloads
    are streamed in bounded chunks, so large voice/image archives are not loaded
    wholly into memory.
    """

    def __init__(
        self,
        path: Path,
        profile: MalieProfile,
        root: _EncryptedLibPDirectory,
        data_base: int,
        file_size: int,
        header_data: bytes,
        index_data: bytes,
        offsets: list[int],
    ):
        self.path = path.expanduser().resolve()
        self.profile = profile
        self.root = root
        self.format = "LIBP"
        self.data_base = data_base
        self.file_size = file_size
        self.header_data = bytes(header_data)
        self.index_data = bytes(index_data)
        self.offsets = list(offsets)
        self.alignment_inferred = False
        self._index_count = len(index_data) // 0x20
        self._files: dict[str, _EncryptedLibPEntry] = {}
        for entry in self._walk_files(root):
            key = entry.internal_path.casefold()
            if key in self._files:
                raise MalieArchiveError(
                    f"Duplicate encrypted Malie archive path (case-insensitive): {entry.internal_path!r}."
                )
            self._files[key] = entry

    @staticmethod
    def _align_up(value: int, alignment: int) -> int:
        return (value + alignment - 1) & ~(alignment - 1)

    @staticmethod
    def _decrypt_range(
        stream: BinaryIO,
        file_size: int,
        offset: int,
        length: int,
        profile: MalieProfile,
        label: str,
    ) -> bytes:
        if offset < 0 or length < 0 or offset + length > file_size:
            raise MalieArchiveError(f"Encrypted Malie {label} range is outside the archive.")
        if length == 0:
            return b""
        aligned_start = offset & ~0xF
        padding = offset - aligned_start
        aligned_length = (padding + length + 0xF) & ~0xF
        if aligned_start + aligned_length > file_size:
            raise MalieArchiveError(f"Encrypted Malie {label} ends in a truncated cipher block.")
        stream.seek(aligned_start)
        encrypted = stream.read(aligned_length)
        if len(encrypted) != aligned_length:
            raise MalieArchiveError(f"Truncated encrypted Malie {label}.")
        output = _bulk_decrypt(encrypted, aligned_start, profile)
        return output[padding:padding + length]

    @staticmethod
    def _decode_name(raw: bytes) -> str:
        raw = raw.split(b"\0", 1)[0]
        if not raw:
            raise MalieArchiveError("An encrypted Malie LIBP index entry has an empty name.")
        try:
            name = raw.decode("cp932", errors="strict")
        except UnicodeDecodeError as exc:
            raise MalieArchiveError("An encrypted Malie LIBP entry name is not valid Shift-JIS.") from exc
        return MalieArchive._validate_leaf_name(name)

    # Known payload signatures, used to prove that a candidate data alignment is the real one.
    _MAGIC_BY_SUFFIX = {
        ".ogg": b"OggS", ".png": b"\x89PNG", ".wav": b"RIFF", ".jpg": b"\xff\xd8", ".jpeg": b"\xff\xd8",
        ".bmp": b"BM", ".psb": b"PSB", ".mp4": None, ".webp": b"RIFF",
    }
    _ALIGNMENT_CANDIDATES = tuple(1 << shift for shift in range(10, 21))  # 1 KiB .. 1 MiB

    @classmethod
    def _signature_score(cls, archive: "EncryptedMalieArchive") -> tuple[int, int]:
        """Return (checked, matched) for up to 24 payloads with a well-known signature."""
        checked = matched = 0
        with archive.path.open("rb") as stream:
            for entry in archive._files.values():
                expected = cls._MAGIC_BY_SUFFIX.get(Path(entry.name).suffix.casefold())
                if not expected or entry.size < len(expected):
                    continue
                head = cls._decrypt_range(stream, archive.file_size, entry.data_offset, len(expected), archive.profile, entry.internal_path)
                checked += 1
                matched += head == expected
                if checked >= 24:
                    break
        return checked, matched

    @classmethod
    def open(cls, path: Path, profile: MalieProfile) -> "EncryptedMalieArchive":
        """Open with ``profile``; if the data does not line up, infer the real data alignment.

        A title's key can be right while its data alignment differs from the bundled scheme.
        That shifts every file, so entries run past the end of the archive or decrypt to junk.
        A candidate alignment is accepted only when every entry fits *and* the decrypted
        payload signatures (OggS, PNG, RIFF, ...) match.
        """
        import dataclasses

        first_error: MalieArchiveError | None = None
        tried: list[int] = []
        alignments = [profile.alignment] + [a for a in cls._ALIGNMENT_CANDIDATES if a != profile.alignment]
        for alignment in alignments:
            candidate = profile if alignment == profile.alignment else dataclasses.replace(profile, alignment=alignment)
            try:
                archive = cls._open_exact(path, candidate)
            except MalieArchiveError as exc:
                if first_error is None:
                    first_error = exc
                    if "did not decrypt to a Malie LIBP signature" in str(exc):
                        raise  # wrong key: alignment cannot help
                tried.append(alignment)
                continue
            checked, matched = cls._signature_score(archive)
            if checked == 0 or matched * 2 >= checked:
                archive.alignment_inferred = alignment != profile.alignment
                return archive
            tried.append(alignment)
            if first_error is None:
                first_error = MalieArchiveError(
                    f"Decrypted file signatures do not match with data alignment 0x{alignment:X} ({matched}/{checked})."
                )
        assert first_error is not None
        layout = cls.describe_layout(path, profile)
        raise MalieArchiveError(
            f"{first_error}{layout} (also tried data alignments "
            + ", ".join(f"0x{a:X}" for a in tried[1:]) + "; none produced entries that fit the file with valid signatures.)"
        ) from first_error

    @classmethod
    def describe_layout(cls, path: Path, profile: MalieProfile) -> str:
        """Best-effort numbers about a LIBP index, for error reports (never raises)."""
        try:
            size = path.stat().st_size
            with path.open("rb") as stream:
                header = cls._decrypt_range(stream, size, 0, 16, profile, "header")
                if header[:4] != b"LIBP":
                    return ""
                index_count, offset_count = struct.unpack_from("<II", header, 4)
                if not (0 < index_count <= MAX_DIRECTORY_ENTRIES and offset_count <= MAX_DIRECTORY_ENTRIES):
                    return ""
                index = cls._decrypt_range(stream, size, 16, index_count * 0x20, profile, "index")
                raw_offsets = cls._decrypt_range(stream, size, 16 + index_count * 0x20, offset_count * 4, profile, "offsets")
            offsets = struct.unpack(f"<{offset_count}I", raw_offsets)
            raw_end = 16 + index_count * 0x20 + offset_count * 4
            base = cls._align_up(raw_end, profile.alignment)
            files = outside = starts_outside = 0
            max_overshoot = 0
            furthest_end = 0
            for i in range(index_count):
                record = index[i * 0x20:(i + 1) * 0x20]
                flags, off_index, entry_size = struct.unpack_from("<III", record, 0x14)
                if not flags & 0x30000 or off_index >= len(offsets):
                    continue
                files += 1
                start = base + (offsets[off_index] << 10)
                end = start + entry_size
                furthest_end = max(furthest_end, end)
                if end > size:
                    outside += 1
                    max_overshoot = max(max_overshoot, end - size)
                    starts_outside += start >= size
            return (
                f"\n      Layout: file {size:,} bytes; {files:,} files, index end 0x{raw_end:X}, data base 0x{base:X} "
                f"(alignment 0x{profile.alignment:X}); {outside:,} files end past EOF "
                f"({starts_outside:,} start past EOF), max overshoot {max_overshoot:,} bytes; "
                f"data would end at {furthest_end:,} bytes"
            )
        except Exception:
            return ""

    @classmethod
    def _open_exact(cls, path: Path, profile: MalieProfile) -> "EncryptedMalieArchive":
        source = path.expanduser().resolve()
        if not source.is_file() or source.is_symlink():
            raise MalieArchiveError("An encrypted Malie archive must be a regular, non-linked file.")
        file_size = source.stat().st_size
        if profile.alignment < 1024 or profile.alignment & (profile.alignment - 1) or profile.alignment % 1024:
            raise MalieArchiveError("The selected Malie profile has an invalid data alignment.")
        if file_size < 16 or file_size > MAX_ARCHIVE_BYTES or file_size % 16:
            raise MalieArchiveError(
                "The encrypted Malie archive size is outside the supported range or is not 16-byte block aligned."
            )
        try:
            validate_malie_profile(profile)
        except ValueError as exc:
            raise MalieArchiveError(str(exc)) from exc

        with source.open("rb") as stream:
            header = cls._decrypt_range(stream, file_size, 0, 16, profile, "header")
            if header[:4] != b"LIBP":
                raise MalieArchiveError("The file did not decrypt to a Malie LIBP signature with this profile.")

            index_count, offset_count = struct.unpack_from("<II", header, 4)
            if index_count < 1 or index_count > MAX_DIRECTORY_ENTRIES:
                raise MalieArchiveError("The encrypted Malie LIBP index count is outside the safety limit.")
            if offset_count > MAX_DIRECTORY_ENTRIES:
                raise MalieArchiveError("The encrypted Malie LIBP offset count is outside the safety limit.")

            index_start = 0x10
            index_length = index_count * 0x20
            offset_start = index_start + index_length
            offset_length = offset_count * 4
            raw_end = offset_start + offset_length
            if raw_end > file_size:
                raise MalieArchiveError("The encrypted Malie LIBP index or offset table exceeds the archive.")

            index_data = cls._decrypt_range(
                stream, file_size, index_start, index_length, profile, "index"
            )
            raw_offsets = cls._decrypt_range(
                stream, file_size, offset_start, offset_length, profile, "offset table"
            )
            offsets = list(struct.unpack(f"<{offset_count}I", raw_offsets)) if offset_count else []
            data_base = cls._align_up(raw_end, profile.alignment)
            if data_base > file_size:
                raise MalieArchiveError("The encrypted Malie LIBP data section begins beyond end of file.")

            root_record = index_data[:0x20]
            root_flags = struct.unpack_from("<I", root_record, 0x14)[0]
            root_index = struct.unpack_from("<I", root_record, 0x18)[0]
            root_count = struct.unpack_from("<I", root_record, 0x1C)[0]
            if root_flags & 0x30000:
                raise MalieArchiveError("The encrypted Malie LIBP root index has file flags.")
            if root_count and (root_index == 0 or root_index + root_count > index_count):
                raise MalieArchiveError("The encrypted Malie LIBP root directory range is invalid.")

            used_index_records: set[int] = {0}
            used_offset_indexes: set[int] = set()

            def read_directory(
                first_index: int,
                count: int,
                prefix: str,
                depth: int,
            ) -> _EncryptedLibPDirectory:
                if depth > MAX_NESTING_DEPTH:
                    raise MalieArchiveError("The encrypted Malie LIBP directory nesting exceeds the safety limit.")
                if count < 0 or first_index < 0 or first_index + count > index_count:
                    raise MalieArchiveError("An encrypted Malie LIBP directory points outside the index.")
                directory = _EncryptedLibPDirectory()
                for item_index in range(first_index, first_index + count):
                    if item_index in used_index_records:
                        raise MalieArchiveError("Encrypted Malie LIBP directory index ranges overlap.")
                    used_index_records.add(item_index)
                    record = index_data[item_index * 0x20:(item_index + 1) * 0x20]
                    name = cls._decode_name(record[:0x14])
                    flags = struct.unpack_from("<I", record, 0x14)[0]
                    offset_index = struct.unpack_from("<I", record, 0x18)[0]
                    entry_size = struct.unpack_from("<I", record, 0x1C)[0]
                    internal_path = f"{prefix}/{name}" if prefix else name

                    if flags & 0x30000:
                        if offset_index >= len(offsets):
                            raise MalieArchiveError(
                                f"Encrypted Malie LIBP file {internal_path!r} has an invalid offset-table index."
                            )
                        if offset_index in used_offset_indexes:
                            raise MalieArchiveError("Encrypted Malie LIBP file entries reuse an offset-table index.")
                        used_offset_indexes.add(offset_index)
                        data_offset = data_base + (offsets[offset_index] << 10)
                        if data_offset < data_base or entry_size > file_size - data_offset:
                            raise MalieArchiveError(
                                f"Encrypted Malie LIBP file {internal_path!r} points outside the data section."
                            )
                        directory.entries.append(_EncryptedLibPEntry(
                            name=name,
                            internal_path=internal_path,
                            flags=flags,
                            index_record_index=item_index,
                            offset_index=offset_index,
                            size=entry_size,
                            data_offset=data_offset,
                        ))
                    else:
                        if entry_size and (offset_index <= first_index or offset_index + entry_size > index_count):
                            raise MalieArchiveError(
                                f"Encrypted Malie LIBP directory {internal_path!r} has an invalid child range."
                            )
                        child = read_directory(
                            offset_index, entry_size, internal_path, depth + 1
                        ) if entry_size else _EncryptedLibPDirectory()
                        directory.entries.append(_EncryptedLibPEntry(
                            name=name,
                            internal_path=internal_path,
                            flags=flags,
                            index_record_index=item_index,
                            offset_index=offset_index,
                            size=entry_size,
                            child=child,
                        ))
                return directory

            root = read_directory(root_index, root_count, "", 0) if root_count else _EncryptedLibPDirectory()
            all_entries = list(cls._walk_files(root))
            if len(all_entries) != offset_count or len(used_offset_indexes) != offset_count:
                raise MalieArchiveError(
                    "The encrypted Malie LIBP file count does not match its offset table."
                )
            ranges = sorted(
                (entry.data_offset, entry.data_offset + entry.size, entry.internal_path)
                for entry in all_entries if entry.size
            )
            previous_end = data_base
            for start, end, name in ranges:
                if start < data_base or start < previous_end:
                    raise MalieArchiveError(
                        f"Encrypted Malie LIBP payload ranges overlap near {name!r}."
                    )
                previous_end = end

        return cls(source, profile, root, data_base, file_size, header, index_data, offsets)

    @staticmethod
    def _walk_files(directory: _EncryptedLibPDirectory):
        for entry in directory.entries:
            if entry.child is not None:
                yield from EncryptedMalieArchive._walk_files(entry.child)
            else:
                yield entry

    @property
    def files(self) -> tuple[str, ...]:
        return tuple(sorted(entry.internal_path for entry in self._files.values()))

    def exec_entries(self) -> list[str]:
        def is_exec_resource(name: str) -> bool:
            stem = Path(name).stem.casefold()
            return (
                stem == "exec"
                or stem.startswith(("exec_", "exec-"))
                or (stem.startswith("exec") and stem[4:].isdigit())
            )
        return [
            entry.internal_path
            for entry in self._files.values()
            if is_exec_resource(entry.name)
        ]

    def _read_payload(self, internal_path: str, *, max_bytes: int = MAX_EXEC_BYTES) -> bytes:
        entry = self._files.get(internal_path.casefold())
        if entry is None:
            raise FileNotFoundError(f"Encrypted Malie archive entry not found: {internal_path}")
        if entry.size > max_bytes:
            raise MalieArchiveError(
                f"Encrypted Malie archive entry {internal_path!r} exceeds the {max_bytes}-byte extraction limit."
            )
        with self.path.open("rb") as stream:
            return self._decrypt_range(
                stream, self.file_size, entry.data_offset, entry.size,
                self.profile, internal_path,
            )

    def read_entry(self, internal_path: str, *, max_bytes: int = MAX_EXEC_BYTES) -> bytes:
        return self._read_payload(internal_path, max_bytes=max_bytes)

    def _copy_decrypted_payload(
        self,
        source: BinaryIO,
        destination: BinaryIO,
        entry: _EncryptedLibPEntry,
    ) -> None:
        remaining = entry.size
        position = entry.data_offset
        chunk_limit = 1024 * 1024
        while remaining:
            take = min(chunk_limit, remaining)
            aligned_take = (take + 15) & ~0xF
            if position + aligned_take > self.file_size:
                raise MalieArchiveError(
                    f"Encrypted Malie payload {entry.internal_path!r} ends in a truncated block."
                )
            source.seek(position)
            chunk = source.read(aligned_take)
            if len(chunk) != aligned_take:
                raise MalieArchiveError(
                    f"Encrypted Malie payload {entry.internal_path!r} is truncated."
                )
            clear = _bulk_decrypt(chunk, position, self.profile)
            destination.write(clear[:take])
            position += aligned_take
            remaining -= take

    @staticmethod
    def _make_index_record(name: str, flags: int, seq: int, count: int) -> bytes:
        encoded = name.encode("cp932", errors="strict")
        if len(encoded) > 20:
            raise MalieArchiveError(
                f"Malie LIBP index name {name!r} exceeds the 20-byte safe limit."
            )
        record = bytearray(0x20)
        record[:len(encoded)] = encoded
        struct.pack_into("<H", record, 0x16, flags)
        struct.pack_into("<I", record, 0x18, seq)
        struct.pack_into("<I", record, 0x1C, count)
        return bytes(record)

    def write_rebuilt(self, output: Path, replacements: dict[str, bytes]) -> None:
        """Append changed payloads and update encrypted metadata in a new archive.

        Existing ciphertext is copied byte-for-byte. Only the encrypted header,
        directory index, offset table, and replacement script payloads are newly
        generated; large untouched asset files are never decrypted/re-encrypted.
        """
        target = output.expanduser().resolve()
        if target == self.path:
            raise MalieArchiveError("Encrypted Malie archive rebuilding never overwrites the source archive.")
        if target.exists():
            raise FileExistsError(f"Encrypted Malie archive output already exists: {target}")

        normalized: dict[str, bytes] = {}
        for name, data in replacements.items():
            key = name.casefold()
            if key not in self._files:
                raise FileNotFoundError(f"Encrypted Malie archive entry not found: {name}")
            if not isinstance(data, bytes) or len(data) > MAX_EXEC_BYTES:
                raise MalieArchiveError(f"Replacement data for {name!r} is invalid or too large.")
            normalized[key] = data
        if not normalized:
            raise MalieArchiveError("No encrypted Malie archive entries were selected for replacement.")

        new_index = bytearray(self.index_data)
        new_offsets = list(self.offsets)
        append_specs: list[tuple[_EncryptedLibPEntry, bytes, int]] = []

        append_position = self._align_up(self.file_size, self.profile.alignment)
        for key, data in normalized.items():
            entry = self._files[key]
            if len(data) > 0xFFFFFFFF:
                raise MalieArchiveError(f"Replacement for {entry.internal_path!r} exceeds the LIBP 32-bit size field.")
            if entry.index_record_index < 0 or (entry.index_record_index + 1) * 0x20 > len(new_index):
                raise MalieArchiveError(f"Invalid index record for {entry.internal_path!r}.")
            if entry.offset_index < 0 or entry.offset_index >= len(new_offsets):
                raise MalieArchiveError(f"Invalid offset table index for {entry.internal_path!r}.")

            if append_position < self.data_base or (append_position - self.data_base) % 0x400:
                raise MalieArchiveError("The encrypted LIBP append offset is not 1 KiB aligned.")
            offset_units = (append_position - self.data_base) // 0x400
            if offset_units > 0xFFFFFFFF:
                raise MalieArchiveError("The encrypted LIBP append offset exceeds its 32-bit table entry.")

            record_offset = entry.index_record_index * 0x20
            struct.pack_into("<I", new_index, record_offset + 0x1C, len(data))
            new_offsets[entry.offset_index] = offset_units
            append_specs.append((entry, data, append_position))

            padded_size = self._align_up(len(data), self.profile.alignment)
            append_position += padded_size

        if append_position > MAX_ARCHIVE_BYTES:
            raise MalieArchiveError("The rebuilt encrypted Malie archive would exceed the 2-GiB safety limit.")

        index_count = len(new_index) // 0x20
        offset_blob = b"".join(struct.pack("<I", value) for value in new_offsets)
        clear_prefix = bytearray(self.data_base)
        clear_prefix[:16] = self.header_data
        clear_prefix[16:16 + len(new_index)] = new_index
        offset_start = 16 + len(new_index)
        clear_prefix[offset_start:offset_start + len(offset_blob)] = offset_blob
        if index_count != self._index_count or len(offset_blob) != len(self.offsets) * 4:
            raise MalieArchiveError("The encrypted LIBP metadata dimensions changed unexpectedly.")

        encrypted_prefix = _bulk_encrypt(bytes(clear_prefix), 0, self.profile)

        target.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w+b",
                prefix=f".{target.name}.kotobridge-",
                suffix=".tmp",
                dir=target.parent,
                delete=False,
            ) as destination:
                temporary_path = Path(destination.name)
                with self.path.open("rb") as original:
                    # Preserve every original payload byte exactly as stored.
                    remaining = self.file_size
                    while remaining:
                        chunk = original.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise MalieArchiveError("The encrypted source archive ended while copying.")
                        destination.write(chunk)
                        remaining -= len(chunk)

                # Replace only the encrypted metadata prefix.
                destination.seek(0)
                destination.write(encrypted_prefix)
                destination.seek(self.file_size)

                for entry, data, expected_position in append_specs:
                    if destination.tell() > expected_position:
                        raise MalieArchiveError("Encrypted LIBP append offsets are not monotonic.")
                    gap_size = expected_position - destination.tell()
                    gap_position = destination.tell()
                    if gap_size % 16:
                        raise MalieArchiveError("Encrypted LIBP append padding is not block aligned.")
                    if gap_size:
                        destination.write(_bulk_encrypt(b"\0" * gap_size, gap_position, self.profile))
                    padded_size = self._align_up(len(data), self.profile.alignment)
                    padded = data + b"\0" * (padded_size - len(data))
                    if len(padded) % 16:
                        raise MalieArchiveError("A replacement EXEC payload is not block aligned after padding.")
                    destination.write(_bulk_encrypt(padded, expected_position, self.profile))

                destination.flush()
                os.fsync(destination.fileno())

            # Re-open and compare each changed entry before exposing the output.
            rebuilt = EncryptedMalieArchive.open(temporary_path, self.profile)
            if rebuilt.files != self.files:
                raise MalieArchiveError("The rebuilt encrypted Malie LIBP file list changed unexpectedly.")
            for key, expected in normalized.items():
                if rebuilt.read_entry(key) != expected:
                    raise MalieArchiveError(
                        f"The rebuilt encrypted Malie LIBP archive did not preserve replacement bytes for {key!r}."
                    )

            try:
                with target.open("xb"):
                    pass
            except FileExistsError:
                raise FileExistsError(f"Encrypted Malie archive output already exists: {target}") from None
            try:
                os.replace(temporary_path, target)
                temporary_path = None
            except Exception:
                target.unlink(missing_ok=True)
                raise
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
