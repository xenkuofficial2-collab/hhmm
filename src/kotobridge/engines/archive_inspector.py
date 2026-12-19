from __future__ import annotations

import json
import os
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path


MAX_SCAN_FILES = 50_000
MAX_SCAN_DEPTH = 32
HEADER_BYTES = 64


@dataclass(frozen=True, slots=True)
class ArchiveSignature:
    tag: str
    description: str
    engine_family: str
    magic: bytes
    source_file: str


@dataclass(frozen=True, slots=True)
class ArchiveCandidate:
    relative_path: str
    size: int
    format_name: str
    engine_family: str
    confidence: str
    evidence: str


@dataclass(frozen=True, slots=True)
class ArchiveScanReport:
    root: Path
    files_scanned: int
    candidates: tuple[ArchiveCandidate, ...]
    skipped_files: int
    limit_reached: bool
    source_module_count: int


# These are byte signatures checked directly against GARbro's upstream
# ArchiveFormat implementations. A match is a format hint, not a successful
# archive-open validation: full directory parsing is intentionally separate.
SIGNATURES: tuple[ArchiveSignature, ...] = (
    ArchiveSignature("XP3", "KiriKiri XP3 archive", "KiriKiri",
                     bytes.fromhex("58 50 33 0D 0A 20 0A 1A 8B 67 01"),
                     "KiriKiri/ArcXP3.cs"),
    ArchiveSignature("LIB", "Malie LIB archive", "Malie",
                     b"LIB\0", "Malie/ArcLIB.cs"),
    ArchiveSignature("LIBU", "Malie LIBU archive", "Malie",
                     b"LIBU", "Malie/ArcLIBU.cs"),
    ArchiveSignature("RPA", "Ren'Py RPA archive", "RenPy",
                     b"RPA-", "RenPy/ArcRPA.cs"),
    ArchiveSignature("YPF", "YU-RIS YPF archive", "YuRis",
                     b"YPF\0", "YuRis/ArcYPF.cs"),
    ArchiveSignature("NPA", "Nitro+ NPA archive", "NitroPlus",
                     bytes.fromhex("4E 50 41 01"), "NitroPlus/ArcNPA.cs"),
    ArchiveSignature("AFA", "AliceSoft System 4 archive", "AliceSoft",
                     b"AFAH", "AliceSoft/ArcAFA.cs"),
    ArchiveSignature("CSPACK", "CatSystem CsPack archive", "CatSystem",
                     b"CsPa", "CatSystem/ArcDAT.cs"),
    ArchiveSignature("BGI-PACK", "BGI/Ethornell ARC archive", "Ethornell",
                     b"Pack", "Ethornell/ArcBGI.cs"),
    ArchiveSignature("BGI-BURI", "BGI/Ethornell ARC v2 archive", "Ethornell",
                     b"BURI", "Ethornell/ArcBGI.cs"),
)


# Extension-only matches are deliberately labelled candidates. Many extensions
# (notably .dat, .arc and .pak) are shared by unrelated engines.
_EXTENSION_HINTS: dict[str, tuple[str, str]] = {
    ".xp3": ("KiriKiri XP3", "KiriKiri"),
    ".rpa": ("Ren'Py RPA", "RenPy"),
    ".ypf": ("YU-RIS YPF", "YuRis"),
    ".npa": ("Nitro+ NPA", "NitroPlus"),
    ".afa": ("AliceSoft AFA", "AliceSoft"),
    ".ald": ("AliceSoft ALD", "AliceSoft"),
    ".pfs": ("Artemis PFS", "Artemis"),
    ".lib": ("Malie LIB/LIBP family", "Malie (candidate only)"),
    ".sdp": ("Malie LIB/SDP family", "Malie (candidate only)"),
    ".arc": ("Multiple GARbro ARC handlers", "Ambiguous"),
    ".pak": ("Multiple GARbro PAK handlers", "Ambiguous"),
    ".dat": ("Multiple GARbro DAT handlers", "Ambiguous"),
}


def load_source_inventory() -> tuple[dict[str, str], ...]:
    """Load the pinned GARbro ArcFormats source-module inventory."""
    resource = files("kotobridge").joinpath("data").joinpath("garbro_archive_sources.json")
    payload = json.loads(resource.read_text(encoding="utf-8"))
    handlers = payload.get("handlers")
    if not isinstance(handlers, list):
        raise ValueError("The bundled GARbro source inventory is malformed.")
    valid: list[dict[str, str]] = []
    for item in handlers:
        if not isinstance(item, dict):
            continue
        engine = item.get("engine_family")
        module = item.get("handler_module")
        source = item.get("source_file")
        url = item.get("source_url")
        if all(isinstance(value, str) and value for value in (engine, module, source, url)):
            valid.append({
                "engine_family": engine,
                "handler_module": module,
                "source_file": source,
                "source_url": url,
            })
    return tuple(valid)


def identify_archive_candidate(path: Path, *, relative_path: str | None = None) -> ArchiveCandidate | None:
    """Inspect only the filename, size, and first 64 bytes of one regular file."""
    source = Path(path)
    if source.is_symlink() or not source.is_file():
        return None
    try:
        size = source.stat().st_size
        with source.open("rb") as stream:
            header = stream.read(HEADER_BYTES)
    except OSError:
        return None

    matches = [item for item in SIGNATURES if header.startswith(item.magic)]
    if matches:
        # Prefer the most specific (longest) signature if prefixes overlap.
        match = max(matches, key=lambda item: len(item.magic))
        return ArchiveCandidate(
            relative_path=relative_path or source.name,
            size=size,
            format_name=match.tag,
            engine_family=match.engine_family,
            confidence="Signature candidate",
            evidence=f"First bytes match {match.tag} signature ({match.magic.hex(' ')}).",
        )

    hint = _EXTENSION_HINTS.get(source.suffix.casefold())
    if hint:
        format_name, engine = hint
        return ArchiveCandidate(
            relative_path=relative_path or source.name,
            size=size,
            format_name=format_name,
            engine_family=engine,
            confidence="Extension candidate only",
            evidence=f"Filename extension {source.suffix.casefold()} is used by one or more GARbro handlers; no indexed signature matched.",
        )
    return None


def scan_folder(
    root: Path,
    *,
    max_files: int = MAX_SCAN_FILES,
    max_depth: int = MAX_SCAN_DEPTH,
) -> ArchiveScanReport:
    """Walk a folder without following symlinks; read no more than 64 bytes per file.

    This is a metadata-only inventory. It does not parse archive directories,
    decrypt, decompress, extract, preview, or modify any file.
    """
    requested = Path(root).expanduser()
    if requested.is_symlink():
        raise ValueError("The selected folder must not be a symbolic link.")
    resolved = requested.resolve(strict=True)
    if not resolved.is_dir():
        raise NotADirectoryError(f"Not a folder: {resolved}")
    if max_files < 1 or max_depth < 0:
        raise ValueError("Scan limits must be positive.")

    candidates: list[ArchiveCandidate] = []
    files_scanned = 0
    skipped = 0
    limit_reached = False

    for current, directories, filenames in os.walk(resolved, topdown=True, followlinks=False):
        current_path = Path(current)
        depth = len(current_path.relative_to(resolved).parts)
        if depth >= max_depth:
            directories[:] = []
        else:
            kept: list[str] = []
            for directory in directories:
                child = current_path / directory
                if child.is_symlink():
                    skipped += 1
                else:
                    kept.append(directory)
            directories[:] = kept

        for filename in sorted(filenames, key=str.casefold):
            if files_scanned >= max_files:
                limit_reached = True
                break
            path = current_path / filename
            if path.is_symlink() or not path.is_file():
                skipped += 1
                continue
            files_scanned += 1
            relative = path.relative_to(resolved).as_posix()
            candidate = identify_archive_candidate(path, relative_path=relative)
            if candidate is not None:
                candidates.append(candidate)
        if limit_reached:
            break

    candidates.sort(key=lambda item: (item.relative_path.casefold(), item.format_name))
    return ArchiveScanReport(
        root=resolved,
        files_scanned=files_scanned,
        candidates=tuple(candidates),
        skipped_files=skipped,
        limit_reached=limit_reached,
        source_module_count=len(load_source_inventory()),
    )
