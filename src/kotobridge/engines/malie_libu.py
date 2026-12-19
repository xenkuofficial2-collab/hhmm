from __future__ import annotations

import os
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from kotobridge.engines.malie_archive import (
    MAX_ARCHIVE_BYTES,
    MAX_DIRECTORY_ENTRIES,
    MAX_EXEC_BYTES,
    MAX_NESTING_DEPTH,
    MalieArchive,
    MalieArchiveError,
)
from kotobridge.engines.malie_cipher import MalieProfile, decrypt_malie_block, encrypt_malie_block, validate_malie_profile


@dataclass(slots=True)
class _EncryptedLibUDirectory:
    base_offset: int
    header: bytes
    index_data: bytes
    entries: list["_EncryptedLibUEntry"] = field(default_factory=list)


@dataclass(slots=True)
class _EncryptedLibUEntry:
    name: str
    internal_path: str
    size: int
    data_offset: int
    record_offset: int
    directory: _EncryptedLibUDirectory
    child: _EncryptedLibUDirectory | None = None


class EncryptedMalieLibUArchive:
    """Validated reader and append-only patcher for Camellia-encrypted LIBU.

    LIBU uses recursive 0x50-byte Unicode-name records instead of LIBP's
    0x20-byte index plus 1-KiB offset table. Existing encrypted payloads are
    retained verbatim; changed files are appended and only affected index
    blocks are rewritten.
    """

    format = "LIBU"

    def __init__(
        self,
        path: Path,
        profile: MalieProfile,
        root: _EncryptedLibUDirectory,
        file_size: int,
    ):
        self.path = path.expanduser().resolve()
        self.profile = profile
        self.root = root
        self.file_size = file_size
        self._files: dict[str, _EncryptedLibUEntry] = {}
        for entry in self._walk_files(root):
            key = entry.internal_path.casefold()
            if key in self._files:
                raise MalieArchiveError(
                    f"Duplicate encrypted Malie LIBU path (case-insensitive): {entry.internal_path!r}."
                )
            self._files[key] = entry

    @staticmethod
    def _align_up(value: int, alignment: int = 16) -> int:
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
            raise MalieArchiveError(f"Encrypted Malie LIBU {label} range is outside the archive.")
        if length == 0:
            return b""
        aligned_start = offset & ~0xF
        padding = offset - aligned_start
        aligned_length = (padding + length + 0xF) & ~0xF
        if aligned_start + aligned_length > file_size:
            raise MalieArchiveError(f"Encrypted Malie LIBU {label} ends in a truncated cipher block.")
        stream.seek(aligned_start)
        encrypted = stream.read(aligned_length)
        if len(encrypted) != aligned_length:
            raise MalieArchiveError(f"Truncated encrypted Malie LIBU {label}.")
        clear = bytearray(aligned_length)
        for block_offset in range(0, aligned_length, 16):
            clear[block_offset:block_offset + 16] = decrypt_malie_block(
                encrypted[block_offset:block_offset + 16],
                aligned_start + block_offset,
                profile,
            )
        return bytes(clear[padding:padding + length])

    @staticmethod
    def _decode_name(raw: bytes) -> str:
        if len(raw) != 0x44:
            raise MalieArchiveError("An encrypted Malie LIBU name record has an invalid length.")
        end = next((index for index in range(0, len(raw), 2) if raw[index:index + 2] == b"\0\0"), len(raw))
        try:
            name = raw[:end].decode("utf-16le", errors="strict")
        except UnicodeDecodeError as exc:
            raise MalieArchiveError("An encrypted Malie LIBU name is not valid UTF-16LE.") from exc
        return MalieArchive._validate_leaf_name(name)

    @classmethod
    def open(cls, path: Path, profile: MalieProfile) -> "EncryptedMalieLibUArchive":
        source = path.expanduser().resolve()
        if not source.is_file() or source.is_symlink():
            raise MalieArchiveError("An encrypted Malie archive must be a regular, non-linked file.")
        file_size = source.stat().st_size
        if file_size < 16 or file_size > MAX_ARCHIVE_BYTES or file_size % 16:
            raise MalieArchiveError(
                "The encrypted Malie archive size is outside the supported range or is not 16-byte block aligned."
            )
        try:
            validate_malie_profile(profile)
        except ValueError as exc:
            raise MalieArchiveError(str(exc)) from exc

        directory_bases: set[int] = set()
        directory_ranges: list[tuple[int, int]] = []
        active_bases: set[int] = set()

        with source.open("rb") as stream:
            def read_directory(base: int, prefix: str, depth: int) -> _EncryptedLibUDirectory | None:
                if depth > MAX_NESTING_DEPTH:
                    raise MalieArchiveError("The encrypted Malie LIBU directory nesting exceeds the safety limit.")
                if base < 0 or base + 16 > file_size:
                    raise MalieArchiveError("An encrypted Malie LIBU directory header is outside the archive.")
                if base in active_bases or base in directory_bases:
                    raise MalieArchiveError("The encrypted Malie LIBU archive contains a recursive or reused directory.")
                header = cls._decrypt_range(stream, file_size, base, 16, profile, "directory header")
                if header[:4] != b"LIBU":
                    return None

                count = struct.unpack_from("<i", header, 8)[0]
                if count < 1 or count > MAX_DIRECTORY_ENTRIES:
                    raise MalieArchiveError("The encrypted Malie LIBU entry count is outside the safety limit.")
                index_start = base + 0x10
                index_length = count * 0x50
                index_end = index_start + index_length
                if index_end > file_size:
                    raise MalieArchiveError("The encrypted Malie LIBU index extends beyond the archive.")
                index_data = cls._decrypt_range(
                    stream, file_size, index_start, index_length, profile, "directory index"
                )
                directory = _EncryptedLibUDirectory(base, header, index_data)
                directory_bases.add(base)
                directory_ranges.append((base, index_end))
                active_bases.add(base)
                try:
                    for record_index in range(count):
                        record_offset = record_index * 0x50
                        record = index_data[record_offset:record_offset + 0x50]
                        name = cls._decode_name(record[:0x44])
                        entry_size = struct.unpack_from("<I", record, 0x44)[0]
                        relative_offset = struct.unpack_from("<q", record, 0x48)[0]
                        if relative_offset < 0 or relative_offset > file_size - base:
                            raise MalieArchiveError(
                                f"Encrypted Malie LIBU entry {name!r} has an invalid relative offset."
                            )
                        absolute_offset = base + relative_offset
                        internal_path = f"{prefix}/{name}" if prefix else name

                        child = None
                        if "." not in name:
                            child = read_directory(absolute_offset, internal_path, depth + 1)
                        if child is not None:
                            directory.entries.append(_EncryptedLibUEntry(
                                name=name,
                                internal_path=internal_path,
                                size=entry_size,
                                data_offset=absolute_offset,
                                record_offset=record_offset,
                                directory=directory,
                                child=child,
                            ))
                            continue

                        if absolute_offset < 16 or absolute_offset > file_size or entry_size > file_size - absolute_offset:
                            raise MalieArchiveError(
                                f"Encrypted Malie LIBU file {internal_path!r} points outside the archive."
                            )
                        directory.entries.append(_EncryptedLibUEntry(
                            name=name,
                            internal_path=internal_path,
                            size=entry_size,
                            data_offset=absolute_offset,
                            record_offset=record_offset,
                            directory=directory,
                        ))
                finally:
                    active_bases.remove(base)
                return directory

            root = read_directory(0, "", 0)
            if root is None:
                raise MalieArchiveError("The file did not decrypt to a Malie LIBU signature with this profile.")

            file_entries = list(cls._walk_files(root))
            ranges = sorted(
                (entry.data_offset, entry.data_offset + entry.size, entry.internal_path)
                for entry in file_entries if entry.size
            )
            previous_end = 0
            for start, end, name in ranges:
                if start < previous_end:
                    raise MalieArchiveError(
                        f"Encrypted Malie LIBU payload ranges overlap near {name!r}."
                    )
                previous_end = end

            previous_directory_end = 0
            for start, end in sorted(directory_ranges):
                if start < previous_directory_end:
                    raise MalieArchiveError("Encrypted Malie LIBU directory indexes overlap.")
                previous_directory_end = end

            for start, end in directory_ranges:
                for payload_start, payload_end, name in ranges:
                    if start < payload_end and payload_start < end:
                        raise MalieArchiveError(
                            f"Encrypted Malie LIBU payload {name!r} overlaps a directory index."
                        )

        return cls(source, profile, root, file_size)

    @staticmethod
    def _walk_files(directory: _EncryptedLibUDirectory):
        for entry in directory.entries:
            if entry.child is not None:
                yield from EncryptedMalieLibUArchive._walk_files(entry.child)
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

    def read_entry(self, internal_path: str, *, max_bytes: int = MAX_EXEC_BYTES) -> bytes:
        entry = self._files.get(internal_path.casefold())
        if entry is None:
            raise FileNotFoundError(f"Encrypted Malie LIBU entry not found: {internal_path}")
        if entry.size > max_bytes:
            raise MalieArchiveError(
                f"Encrypted Malie LIBU entry {internal_path!r} exceeds the {max_bytes}-byte extraction limit."
            )
        with self.path.open("rb") as stream:
            return self._decrypt_range(
                stream, self.file_size, entry.data_offset, entry.size,
                self.profile, internal_path,
            )

    def write_rebuilt(self, output: Path, replacements: dict[str, bytes]) -> None:
        """Append changed files and patch encrypted LIBU indexes in a new archive."""
        target = output.expanduser().resolve()
        if target == self.path:
            raise MalieArchiveError("Encrypted Malie LIBU rebuilding never overwrites the source archive.")
        if target.exists():
            raise FileExistsError(f"Encrypted Malie LIBU output already exists: {target}")

        normalized: dict[str, bytes] = {}
        for name, data in replacements.items():
            key = name.casefold()
            if key not in self._files:
                raise FileNotFoundError(f"Encrypted Malie LIBU entry not found: {name}")
            if not isinstance(data, bytes) or len(data) > MAX_EXEC_BYTES:
                raise MalieArchiveError(f"Replacement data for {name!r} is invalid or too large.")
            normalized[key] = data
        if not normalized:
            raise MalieArchiveError("No encrypted Malie LIBU entries were selected for replacement.")

        new_indexes: dict[int, bytearray] = {}
        append_specs: list[tuple[bytes, int]] = []
        append_position = self._align_up(self.file_size)
        for key, data in normalized.items():
            entry = self._files[key]
            relative_offset = append_position - entry.directory.base_offset
            if relative_offset < 0 or relative_offset > 0x7FFFFFFFFFFFFFFF:
                raise MalieArchiveError("An encrypted LIBU replacement offset exceeds its signed 64-bit field.")
            if len(data) > 0xFFFFFFFF:
                raise MalieArchiveError("An encrypted LIBU replacement exceeds its 32-bit size field.")

            directory_key = id(entry.directory)
            index_data = new_indexes.setdefault(directory_key, bytearray(entry.directory.index_data))
            struct.pack_into("<I", index_data, entry.record_offset + 0x44, len(data))
            struct.pack_into("<q", index_data, entry.record_offset + 0x48, relative_offset)
            append_specs.append((data, append_position))
            append_position += self._align_up(len(data))

        if append_position > MAX_ARCHIVE_BYTES:
            raise MalieArchiveError("The rebuilt encrypted Malie LIBU archive would exceed the 2-GiB safety limit.")

        directories = {
            id(directory): directory
            for directory in self._walk_directories(self.root)
            if id(directory) in new_indexes
        }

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
                            raise MalieArchiveError("The encrypted Malie LIBU source was truncated while copying.")
                        destination.write(chunk)
                        remaining -= len(chunk)

                    # Patch plaintext index bytes at cipher-block granularity. This
                    # also preserves bytes adjacent to an index if a directory base
                    # is not naturally aligned to a 16-byte cipher boundary.
                    clear_blocks: dict[int, bytearray] = {}
                    for directory_id, updated_index in new_indexes.items():
                        directory = directories[directory_id]
                        absolute_start = directory.base_offset + 0x10
                        for byte_index, value in enumerate(updated_index):
                            absolute = absolute_start + byte_index
                            block_start = absolute & ~0xF
                            clear_block = clear_blocks.get(block_start)
                            if clear_block is None:
                                source.seek(block_start)
                                encrypted_block = source.read(16)
                                if len(encrypted_block) != 16:
                                    raise MalieArchiveError("A LIBU index update touches a truncated cipher block.")
                                clear_block = bytearray(decrypt_malie_block(encrypted_block, block_start, self.profile))
                                clear_blocks[block_start] = clear_block
                            clear_block[absolute - block_start] = value

                    for block_start, clear_block in clear_blocks.items():
                        destination.seek(block_start)
                        destination.write(encrypt_malie_block(bytes(clear_block), block_start, self.profile))

                    # Payloads are stored at fresh 16-byte boundaries. Their
                    # unused final block bytes are encrypted zero padding.
                    for data, absolute in append_specs:
                        destination.seek(absolute)
                        padded_length = self._align_up(len(data))
                        padded = data + bytes(padded_length - len(data))
                        for offset in range(0, padded_length, 16):
                            destination.write(encrypt_malie_block(
                                padded[offset:offset + 16], absolute + offset, self.profile
                            ))

                    destination.flush()
                    os.fsync(destination.fileno())

            rebuilt = EncryptedMalieLibUArchive.open(temporary_path, self.profile)
            if set(rebuilt._files) != set(self._files):
                raise MalieArchiveError("The rebuilt encrypted LIBU entry list changed unexpectedly.")
            for key, expected in normalized.items():
                if rebuilt.read_entry(key) != expected:
                    raise MalieArchiveError(
                        f"The rebuilt encrypted LIBU archive did not preserve replacement bytes for {key!r}."
                    )

            try:
                with target.open("xb"):
                    pass
            except FileExistsError:
                raise FileExistsError(f"Encrypted Malie LIBU output already exists: {target}") from None
            try:
                os.replace(temporary_path, target)
                temporary_path = None
            except Exception:
                target.unlink(missing_ok=True)
                raise
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    @staticmethod
    def _walk_directories(directory: _EncryptedLibUDirectory):
        yield directory
        for entry in directory.entries:
            if entry.child is not None:
                yield from EncryptedMalieLibUArchive._walk_directories(entry.child)
