from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import struct
from typing import Any


@dataclass(slots=True)
class PeEvidence:
    path: str
    machine: str | None = None
    pe_kind: str | None = None
    imported_dlls: list[str] | None = None
    embedded_malie_string: bool = False
    malie_markers: list[str] | None = None
    is_malie: bool = False
    confidence: str = "none"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class MalieGameInspection:
    root: str
    engine: str = "Unknown"
    confidence: str = "none"
    executable: str | None = None
    pe: PeEvidence | None = None
    has_data_directory: bool = False
    data_archives: list[str] | None = None
    resource_candidates: list[str] | None = None
    loose_exec_files: list[str] | None = None
    malie_support_files: list[str] | None = None
    notes: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        if self.pe:
            result["pe"] = self.pe.to_dict()
        return result


def _read_c_string(data: bytes, offset: int, limit: int = 4096) -> str | None:
    if offset < 0 or offset >= len(data):
        return None
    end = data.find(b"\x00", offset, min(len(data), offset + limit))
    if end < 0:
        return None
    try:
        return data[offset:end].decode("ascii", errors="strict")
    except UnicodeDecodeError:
        return None


def inspect_pe_for_malie(path: Path) -> PeEvidence:
    """Inspect a PE executable for Malie System markers without executing it."""
    path = path.expanduser().resolve()
    evidence = PeEvidence(path=str(path), imported_dlls=[], malie_markers=[])
    try:
        data = path.read_bytes()
    except OSError as exc:
        evidence.error = f"Could not read executable: {exc}"
        return evidence

    if len(data) < 0x40 or data[:2] != b"MZ":
        evidence.error = "Not a valid DOS/PE executable (missing MZ header)."
        return evidence

    try:
        pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
        if pe_offset + 24 > len(data) or data[pe_offset:pe_offset + 4] != b"PE\x00\x00":
            raise ValueError("Missing PE signature.")
        machine, section_count, _timestamp, _sym_ptr, _sym_count, optional_size, _chars = struct.unpack_from(
            "<HHIIIHH", data, pe_offset + 4
        )
        optional_offset = pe_offset + 24
        if optional_offset + optional_size > len(data) or optional_size < 96:
            raise ValueError("Invalid optional-header size.")
        magic = struct.unpack_from("<H", data, optional_offset)[0]
        if magic == 0x10B:
            evidence.pe_kind = "PE32"
            data_directory_offset = optional_offset + 96
        elif magic == 0x20B:
            evidence.pe_kind = "PE32+"
            data_directory_offset = optional_offset + 112
        else:
            raise ValueError(f"Unsupported PE optional-header magic: 0x{magic:04x}.")

        evidence.machine = {
            0x014C: "x86",
            0x8664: "x64",
            0x01C0: "ARM",
            0xAA64: "ARM64",
        }.get(machine, f"unknown-0x{machine:04x}")

        section_offset = optional_offset + optional_size
        sections: list[tuple[int, int, int, int]] = []
        for index in range(section_count):
            off = section_offset + index * 40
            if off + 40 > len(data):
                raise ValueError("Truncated section table.")
            virtual_size, virtual_address, raw_size, raw_offset = struct.unpack_from("<IIII", data, off + 8)
            sections.append((virtual_address, max(virtual_size, raw_size), raw_offset, raw_size))

        def rva_to_offset(rva: int) -> int | None:
            for virtual_address, span, raw_offset, raw_size in sections:
                if virtual_address <= rva < virtual_address + span:
                    relative = rva - virtual_address
                    if relative >= raw_size:
                        return None
                    candidate = raw_offset + relative
                    return candidate if candidate < len(data) else None
            return rva if rva < section_offset and rva < len(data) else None

        imported: set[str] = set()
        import_directory_offset = data_directory_offset + 8
        if import_directory_offset + 8 <= optional_offset + optional_size:
            import_rva, import_size = struct.unpack_from("<II", data, import_directory_offset)
            import_offset = rva_to_offset(import_rva) if import_rva else None
            if import_offset is not None:
                max_descriptors = min(4096, max(1, import_size // 20 + 1))
                for index in range(max_descriptors):
                    descriptor_offset = import_offset + index * 20
                    if descriptor_offset + 20 > len(data):
                        break
                    descriptor = struct.unpack_from("<IIIII", data, descriptor_offset)
                    if not any(descriptor):
                        break
                    name_offset = rva_to_offset(descriptor[3])
                    name = _read_c_string(data, name_offset) if name_offset is not None else None
                    if name:
                        imported.add(name.casefold())
        evidence.imported_dlls = sorted(imported)

        lower = data.lower()
        if b"malie system" in lower or b"greenwood.light.malie.exe" in lower:
            evidence.embedded_malie_string = True
            evidence.malie_markers.append("embedded Malie System string")
        for marker in (b"malieflag", b"malie_avp", b"malie_protect"):
            if marker in lower:
                evidence.malie_markers.append(marker.decode("ascii"))
        if "kdays.dll" in imported:
            evidence.malie_markers.append("kDays.dll import")

        evidence.is_malie = bool(
            evidence.embedded_malie_string
            or (
                "kdays.dll" in imported
                and path.name.casefold() in {"malie.exe", "malie_chs.exe"}
            )
            or (
                path.name.casefold() in {"malie.exe", "malie_chs.exe"}
                and "malieflag" in evidence.malie_markers
            )
        )
        if evidence.embedded_malie_string and "kdays.dll" in imported:
            evidence.confidence = "very-high"
        elif evidence.is_malie:
            evidence.confidence = "high"
        else:
            evidence.confidence = "none"
    except (ValueError, struct.error, OverflowError) as exc:
        evidence.error = f"PE inspection failed safely: {exc}"

    return evidence


def _safe_rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.name


def inspect_malie_game_folder(folder: Path) -> MalieGameInspection:
    """Identify a Malie game and inventory likely paths without changing files."""
    root = folder.expanduser().resolve()
    result = MalieGameInspection(
        root=str(root),
        data_archives=[],
        resource_candidates=[],
        loose_exec_files=[],
        malie_support_files=[],
        notes=[],
    )
    if not root.is_dir():
        result.notes.append("The selected path is not a directory.")
        return result

    preferred_names = ("malie.exe", "malie_chs.exe")
    candidates: list[Path] = []
    for name in preferred_names:
        candidate = root / name
        if candidate.is_file() and not candidate.is_symlink():
            candidates.append(candidate)
    if not candidates:
        candidates.extend(
            p for p in root.glob("*.exe")
            if p.is_file() and not p.is_symlink()
        )

    inspected = [inspect_pe_for_malie(path) for path in candidates[:20]]
    match = next((item for item in inspected if item.is_malie), None)
    if match:
        result.engine = "Malie System"
        result.confidence = match.confidence
        result.executable = match.path
        result.pe = match
    else:
        result.notes.append("No Malie System PE marker was found in the game's root executables.")

    data_dir = next(
        (candidate for candidate in (root / "data", root / "Data")
         if candidate.is_dir() and not candidate.is_symlink()),
        None,
    )
    result.has_data_directory = data_dir is not None

    seen: set[Path] = set()

    def add_archive_candidate(item: Path) -> None:
        if item.is_file() and not item.is_symlink() and item.suffix.casefold() in {
            ".dat", ".lib", ".libp", ".libu", ".bin", ".pak", ".arc", ".pac", ".pck", ".sdp"
        }:
            resolved = item.resolve()
            if resolved not in seen:
                result.data_archives.append(_safe_rel(root, item))
                seen.add(resolved)

    def add_resource_candidate(item: Path) -> None:
        if not item.is_file() or item.is_symlink():
            return
        suffix = item.suffix.casefold()
        name = item.name.casefold()
        likely_suffix = suffix in {
            ".dat", ".lib", ".libp", ".libu", ".bin", ".pak", ".arc", ".pac", ".xp3", ".sdp"
        }
        likely_name = any(token in name for token in ("exec", "script", "scenario", "resource", "archive", "pack"))
        if not (likely_suffix or likely_name):
            return
        relative = _safe_rel(root, item)
        if relative not in result.resource_candidates and len(result.resource_candidates) < 100:
            result.resource_candidates.append(relative)

    # Check likely archive files alongside the executable.
    try:
        for item in root.iterdir():
            add_archive_candidate(item)
            add_resource_candidate(item)
    except OSError as exc:
        result.notes.append(f"Could not inventory root-level resources: {exc}")

    if data_dir:
        # Malie games commonly nest scripts and archives below data/system,
        # data/resource, or other edition-specific subfolders. Walk the data
        # tree without following links, with a hard cap for unusual folders.
        pending: list[tuple[Path, int]] = [(data_dir, 0)]
        visited_files = 0
        maximum_files = 100_000
        maximum_depth = 32
        while pending and visited_files < maximum_files:
            directory, depth = pending.pop()
            try:
                children = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
            except OSError as exc:
                result.notes.append(f"Could not inspect resource directory {_safe_rel(root, directory)}: {exc}")
                continue

            for item in children:
                if item.is_symlink():
                    continue
                try:
                    if item.is_dir():
                        if depth < maximum_depth:
                            pending.append((item, depth + 1))
                        continue
                    if not item.is_file():
                        continue
                except OSError:
                    continue

                visited_files += 1
                add_archive_candidate(item)
                add_resource_candidate(item)
                if item.name.casefold().startswith("exec"):
                    rel_name = _safe_rel(root, item)
                    if rel_name not in result.loose_exec_files:
                        result.loose_exec_files.append(rel_name)

                if visited_files >= maximum_files:
                    result.notes.append(
                        f"Resource inventory stopped after the {maximum_files:,}-file safety limit."
                    )
                    break

    for name in ("kDays.dll", "maliegdf.dll", "maliesetup.dll", "malie.ini", "as.ini"):
        item = root / name
        if item.is_file() and not item.is_symlink():
            result.malie_support_files.append(name)

    if result.engine == "Malie System":
        if not result.data_archives and not result.loose_exec_files:
            result.notes.append(
                "The engine executable is present, but no common Malie archive/EXEC files were found at expected locations."
            )
        elif result.data_archives:
            result.notes.append("Likely .dat/.lib archive files were inventoried; their contents still need format validation.")
        if result.resource_candidates and not result.data_archives:
            result.notes.append(
                "Other possible resource containers were found by extension or filename, but are not assumed to be Malie archives."
            )
        if result.loose_exec_files:
            result.notes.append("A loose EXEC candidate was found; its exact script structure needs round-trip validation.")
        if len(result.resource_candidates) >= 100:
            result.notes.append("The diagnostic resource-candidate list was capped at 100 paths.")
    return result
