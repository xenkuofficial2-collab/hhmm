from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from kotobridge import garbro
from kotobridge.engines.base import EngineAdapter
from kotobridge.engines.malie_archive import EncryptedMalieArchive, MalieArchive, MalieArchiveError
from kotobridge.engines.malie_libu import EncryptedMalieLibUArchive
from kotobridge.engines.malie_camellia import candidate_profiles, profile_for_game
from kotobridge.engines.malie_cipher import decrypt_malie_block, detect_profile
from kotobridge.engines.malie_probe import inspect_malie_game_folder
from kotobridge.engines.native_engine import _run_host
from kotobridge.models import TranslationEntry

_MALIE_PROFILE_DIAGNOSTIC_GUIDANCE = (
    "How to interpret these checks:\n"
    "  - A LIBP/LIBU header miss means this selected profile did not validate either known encrypted archive layout.\n"
    "  - A LIBP fingerprint NO MATCH only rejects the standard empty-root marker under this profile; it does not prove the file is not Malie or rule out other variants.\n"
    "  - A candidate skipped by the raw-EXEC size limit was not tested by the VM parser.\n"
    "  - The resource inventory is metadata-only (name, size and first 16 bytes), not a full scan or identification of arbitrary containers."
)

from kotobridge.placeholders import validate_protected_tokens


_MAX_EXEC_ROWS = 500_000
_SUPPORTED_EXEC_ARCHIVE_SIGNATURES = {b"LIB\0", b"LIBU"}
_RAW_EXEC_PROBE_MAX_FILE_BYTES = 32 * 1024 * 1024
_RAW_EXEC_PROBE_MAX_TOTAL_BYTES = 64 * 1024 * 1024
_RAW_EXEC_PROBE_MAX_FILES = 8
_GARBRO_EXEC_MAX_BYTES = 512 * 1024 * 1024
_GARBRO_EXEC_MAX_ENTRIES = 64
_GARBRO_EXEC_MAX_TOTAL_BYTES = 1024 * 1024 * 1024
_GARBRO_OPAQUE_PROBE_MAX_FILE_BYTES = 32 * 1024 * 1024
_GARBRO_OPAQUE_PROBE_MAX_TOTAL_BYTES = 64 * 1024 * 1024
_GARBRO_OPAQUE_PROBE_MAX_FILES = 8


def _safe_relative_only(relative: str) -> None:
    if not relative or "\\" in relative:
        raise ValueError(f"Unsafe Malie resource path: {relative!r}.")
    posix = PurePosixPath(relative)
    windows = PureWindowsPath(relative)
    if (
        posix.is_absolute() or windows.is_absolute() or windows.drive
        or posix.as_posix() != relative or not posix.parts
        or any(part in ("", ".", "..") for part in posix.parts)
    ):
        raise ValueError(f"Unsafe Malie resource path: {relative!r}.")


def _safe_game_file(root: Path, relative: str) -> Path:
    _safe_relative_only(relative)
    candidate = root.joinpath(*PurePosixPath(relative).parts)
    current = root
    for part in PurePosixPath(relative).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Malie resources may not traverse symbolic links: {relative}.")
    try:
        candidate.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"Malie resource escaped the selected game folder: {relative}.") from exc
    if not candidate.is_file():
        raise FileNotFoundError(f"Malie resource file is missing: {relative}.")
    return candidate


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if path.stat().st_size > 128 * 1024 * 1024:
        raise ValueError("The Malie extraction output is larger than the 128 MiB safety limit.")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            if len(line) > 8 * 1024 * 1024:
                raise ValueError(f"Malie extraction row {line_no} exceeds the 8 MiB line limit.")
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"Malie extraction row {line_no} is not a JSON object.")
            rows.append(row)
            if len(rows) > _MAX_EXEC_ROWS:
                raise ValueError("The Malie extraction contains more than 500,000 rows.")
    return rows


def _validate_locator(entry: TranslationEntry) -> tuple[str, str, str | None, str, int, str | None]:
    locator = entry.locator or []
    if not locator:
        raise ValueError(f"Invalid Malie translation locator for {entry.file}.")

    if locator[0] == "malie-vm":
        if len(locator) < 4:
            raise ValueError(f"Invalid loose Malie EXEC locator for {entry.file}.")
        resource_path, inner_path = locator[1], None
        kind, index = locator[2], locator[3]
        tag = locator[4] if len(locator) > 4 else None
    elif locator[0] in ("malie-vm-archive", "malie-vm-garbro-archive"):
        if len(locator) < 5:
            raise ValueError(f"Invalid archived Malie EXEC locator for {entry.file}.")
        resource_path, inner_path = locator[1], locator[2]
        kind, index = locator[3], locator[4]
        tag = locator[5] if len(locator) > 5 else None
        if not isinstance(inner_path, str):
            raise ValueError(f"Invalid Malie archive entry locator for {entry.file}.")
        _safe_relative_only(inner_path)
    else:
        raise ValueError(f"Invalid Malie translation locator for {entry.file}.")

    if not isinstance(resource_path, str) or kind not in ("dialogue", "data"):
        raise ValueError(f"Invalid Malie translation locator for {entry.file}.")
    if not isinstance(index, int) or index < 0:
        raise ValueError(f"Invalid Malie string index for {entry.file}.")
    if kind == "data" and tag not in ("Name", "Select"):
        raise ValueError(f"Unsupported Malie data-string role for {entry.file}.")
    _safe_relative_only(resource_path)
    return str(locator[0]), resource_path, inner_path, kind, index, tag


def _read_archive_signature(path: Path) -> bytes:
    with path.open("rb") as stream:
        return stream.read(4)


class MalieAdapter(EngineAdapter):
    """Native Malie VM extraction/reinsertion for loose, plain, and profiled encrypted Malie EXEC.

    Loose EXEC and unencrypted LIB/LIBU are read directly. A known game profile
    may unlock encrypted LIBP or LIBU after the decrypted directory data passes
    strict structural validation.
    """

    engine_id = "malie"
    display_name = "Malie System"

    @classmethod
    def detect(cls, root: Path) -> bool:
        return inspect_malie_game_folder(root).engine == "Malie System"

    @staticmethod
    def _exec_files(root: Path) -> list[tuple[str, Path]]:
        info = inspect_malie_game_folder(root)
        found: list[tuple[str, Path]] = []
        seen: set[str] = set()
        for relative in info.loose_exec_files or []:
            _safe_relative_only(relative)
            key = relative.casefold()
            if key in seen:
                continue
            seen.add(key)
            found.append((relative, _safe_game_file(root, relative)))
        found.sort(key=lambda pair: (
            0 if pair[0].casefold().endswith("system/exec.dat") else 1,
            pair[0].casefold(),
        ))
        return found

    @staticmethod
    def _probe_raw_exec_candidates(
        root: Path,
        candidate_paths: list[str],
    ) -> tuple[list[tuple[str, Path]], list[str]]:
        """Try small opaque data files as loose EXEC, accepting only parser-verified files.

        This fallback is deliberately bounded. Large game archives are inventoried but
        never fed wholesale to the VM parser, and a file is accepted only when the
        built-in parser completes its byte-identical round trip and exports text rows.
        """
        planned: list[tuple[int, str, Path]] = []
        diagnostics: list[str] = []
        seen: set[str] = set()
        for relative in candidate_paths:
            if not isinstance(relative, str) or relative.casefold() in seen:
                continue
            seen.add(relative.casefold())
            suffix = Path(relative).suffix.casefold()
            if suffix not in {".dat", ".bin", ".exec"}:
                continue
            try:
                path = _safe_game_file(root, relative)
                size = path.stat().st_size
            except (OSError, ValueError) as exc:
                diagnostics.append(f"{relative}: could not inspect candidate ({str(exc)[:160]}).")
                continue
            if size <= 0:
                diagnostics.append(f"{relative}: skipped empty file.")
                continue
            if size > _RAW_EXEC_PROBE_MAX_FILE_BYTES:
                diagnostics.append(
                    f"{relative}: not tested as raw EXEC; {size:,} bytes exceeds the "
                    f"{_RAW_EXEC_PROBE_MAX_FILE_BYTES // (1024 * 1024)} MiB per-file limit."
                )
                continue
            planned.append((size, relative, path))

        # Test the smallest candidates first. This prioritizes standalone script
        # resources such as a compact data5.dat without reading multi-gigabyte packs.
        planned.sort(key=lambda item: (item[0], item[1].casefold()))
        selected: list[tuple[int, str, Path]] = []
        total_bytes = 0
        for size, relative, path in planned:
            if len(selected) >= _RAW_EXEC_PROBE_MAX_FILES:
                diagnostics.append(
                    f"{relative}: not tested as raw EXEC; the "
                    f"{_RAW_EXEC_PROBE_MAX_FILES}-file probe limit was reached."
                )
                continue
            if total_bytes + size > _RAW_EXEC_PROBE_MAX_TOTAL_BYTES:
                diagnostics.append(
                    f"{relative}: not tested as raw EXEC; the combined probe size limit was reached."
                )
                continue
            selected.append((size, relative, path))
            total_bytes += size

        found: list[tuple[str, Path]] = []
        with tempfile.TemporaryDirectory(prefix="kotobridge-malie-raw-probe-") as temp_name:
            workspace = Path(temp_name)
            for index, (_size, relative, path) in enumerate(selected):
                rows_path = workspace / f"probe-{index:04d}.jsonl"
                try:
                    report = _run_host(["malie-extract", str(path), str(rows_path)])
                    rows = _read_jsonl(rows_path)
                    if report.get("rows") is not None and int(report["rows"]) != len(rows):
                        raise ValueError("The Malie host row count did not match its JSONL output.")
                    if report.get("success") is True and rows:
                        found.append((relative, path))
                        diagnostics.append(
                            f"{relative}: accepted as a loose EXEC by the built-in Malie VM parser "
                            f"({len(rows):,} translatable rows; source file left unchanged)."
                        )
                    else:
                        diagnostics.append(
                            f"{relative}: not a loose EXEC (the parser returned no validated text rows)."
                        )
                except Exception as exc:
                    message = " ".join(str(exc).split())[:200]
                    diagnostics.append(
                        f"{relative}: not a loose EXEC ({message or type(exc).__name__})."
                    )
        return found, diagnostics

    @staticmethod
    def _probe_libp_empty_root_marker(path: Path, profile) -> str:
        """Check the known LIBP empty-root index block without scanning the archive.

        Standard Malie LIBP archives begin with a 0x10-byte header followed by a
        0x20-byte root index record. The first 16 bytes of that root record are an
        empty name and therefore decrypt to zero. This is a diagnostic fingerprint
        only; a positive result is never enough to accept an archive.
        """
        try:
            with path.open("rb") as stream:
                stream.seek(0x10)
                encrypted = stream.read(16)
        except OSError as exc:
            return f"could not read offset 0x10 ({str(exc)[:160]})"
        if len(encrypted) != 16:
            return "no complete 16-byte root-index block at offset 0x10"
        try:
            clear = decrypt_malie_block(encrypted, 0x10, profile)
        except Exception as exc:
            return f"could not decrypt the marker ({str(exc)[:160]})"
        if clear == bytes(16):
            return "MATCH: decrypts to the expected 16 zero bytes"
        return f"NO MATCH: decrypted marker is {clear.hex(' ')}"


    @staticmethod
    def _archives_with_exec(
        root: Path,
        archive_paths: list[str],
        *,
        fail_if_no_exec: bool = False,
        profile_diagnostics: list[str] | None = None,
    ) -> list[tuple[str, MalieArchive | EncryptedMalieArchive | EncryptedMalieLibUArchive, list[str]]]:
        found: list[tuple[str, MalieArchive | EncryptedMalieArchive | EncryptedMalieLibUArchive, list[str]]] = []
        encrypted_without_profile: list[str] = []
        validated_without_exec: list[tuple[str, tuple[str, ...]]] = []
        preferred_profile = profile_for_game(root)
        candidates = candidate_profiles(root)

        for relative in archive_paths:
            archive_path = _safe_game_file(root, relative)
            signature = _read_archive_signature(archive_path)
            suffix = archive_path.suffix.casefold()

            # Pick the title scheme from the file itself (GARbro tries every known scheme),
            # not only from the folder name. A custom/folder profile is the fallback so its
            # diagnostics still appear when nothing decrypts.
            profile = preferred_profile
            if (
                signature not in _SUPPORTED_EXEC_ARCHIVE_SIGNATURES
                and suffix in {".dat", ".bin", ".lib", ".libp", ".libu", ".sdp"}
            ):
                detected = detect_profile(archive_path, candidates)
                if detected is not None:
                    profile = detected
                    if profile_diagnostics is not None:
                        profile_diagnostics.append(
                            f"{relative}: header matched the {detected.name} "
                            f"({'CFI' if hasattr(detected, 'rotate_key') else 'Camellia'}) scheme."
                        )
                elif profile_diagnostics is not None:
                    profile_diagnostics.append(
                        f"{relative}: none of the {len(candidates)} known Malie title schemes decrypted a "
                        "LIBP/LIBU header (this archive may use a scheme that is not in GARbro's list). "
                        "Use 'Find key from running game' to recover the key."
                    )

            if signature in _SUPPORTED_EXEC_ARCHIVE_SIGNATURES:
                try:
                    archive = MalieArchive.open(archive_path)
                except MalieArchiveError as exc:
                    raise ValueError(f"Could not safely read Malie archive {relative}: {exc}") from exc
                exec_names = archive.exec_entries()
                if exec_names:
                    found.append((relative, archive, exec_names))
                else:
                    validated_without_exec.append((relative, archive.files[:20]))
                continue

            # Encrypted LIBP/LIBU archives have no plaintext signature on disk.
            # Only try an encrypted parse with a game-specific profile, and only
            # accept it after the decrypted directory validates end-to-end.
            if profile is not None and suffix in {".dat", ".bin", ".lib", ".libp", ".libu", ".sdp"}:
                try:
                    archive = EncryptedMalieArchive.open(archive_path, profile)
                except MalieArchiveError as libp_error:
                    message = str(libp_error)
                    if "did not decrypt to a Malie LIBP signature" not in message:
                        # Once LIBP has decrypted, malformed metadata is a hard
                        # validation failure; do not reinterpret it as another format.
                        if suffix in {".lib", ".libp"} or (
                            "not 16-byte block aligned" not in message
                            and "outside the supported range" not in message
                        ):
                            raise ValueError(
                                f"Could not validate encrypted Malie archive {relative} with the "
                                f"{profile.name} profile: {libp_error}"
                            ) from libp_error
                        if profile_diagnostics is not None:
                            profile_diagnostics.append(
                                f"{relative}: profile could not be tested as encrypted LIBP ({message})."
                            )
                        continue

                    # Malie can also encrypt LIBU directories. Its directory
                    # records are Unicode 0x50-byte entries, not LIBP's index /
                    # offset-table layout. Test that format with the same profile.
                    try:
                        archive = EncryptedMalieLibUArchive.open(archive_path, profile)
                    except MalieArchiveError as libu_error:
                        libu_message = str(libu_error)
                        probe_miss = (
                            "did not decrypt to a Malie LIBU signature" in libu_message
                            or "not 16-byte block aligned" in libu_message
                            or "outside the supported range" in libu_message
                        )
                        if suffix in {".lib", ".libp"} or not probe_miss:
                            raise ValueError(
                                f"Could not validate encrypted Malie archive {relative} with the "
                                f"{profile.name} profile as LIBP or LIBU: {libp_error}; {libu_error}"
                            ) from libu_error
                        if profile_diagnostics is not None:
                            profile_diagnostics.append(
                                f"{relative}: profile did not decrypt a LIBP or LIBU header "
                                f"(LIBP: {libp_error}; LIBU: {libu_error})."
                            )
                            if suffix in {".dat", ".bin", ".lib", ".libp", ".libu", ".sdp"}:
                                fingerprint = MalieAdapter._probe_libp_empty_root_marker(
                                    archive_path, profile
                                )
                                profile_diagnostics.append(
                                    f"{relative}: standard LIBP empty-root fingerprint at offset 0x10: "
                                    f"{fingerprint}."
                                )
                        continue

                exec_names = archive.exec_entries()
                if exec_names:
                    found.append((relative, archive, exec_names))
                    if profile_diagnostics is not None:
                        profile_diagnostics.append(
                            f"{relative}: encrypted {archive.format} index validated; "
                            f"{len(archive.files):,} entries, {len(exec_names):,} EXEC candidates."
                        )
                else:
                    validated_without_exec.append((relative, archive.files[:20]))
                    if profile_diagnostics is not None:
                        profile_diagnostics.append(
                            f"{relative}: encrypted {archive.format} index validated, "
                            "but no supported EXEC filename was found."
                        )
                continue

            if signature == b"LIBP" or suffix in {".libp", ".libu"}:
                encrypted_without_profile.append(relative)
                continue

            if suffix == ".lib":
                raise ValueError(
                    f"Unrecognized Malie .lib container {relative}; it may be encrypted or use an unsupported layout. "
                    "The adapter stopped instead of skipping a possible script archive."
                )

        if encrypted_without_profile:
            raise ValueError(
                "KotoBridge found encrypted LIBP/LIBU (Malie) candidates, but no matching game profile is available "
                "to validate them. The extraction stopped rather than creating a partial translation. "
                "Candidates: " + ", ".join(encrypted_without_profile[:12])
            )
        if fail_if_no_exec and not found and validated_without_exec:
            details = []
            for relative, names in validated_without_exec[:8]:
                preview = ", ".join(names) if names else "(empty archive index)"
                details.append(f"  - {relative}: {preview}")
            raise ValueError(
                "KotoBridge decrypted and validated the Malie archive index, but could not find a script resource "
                "it can currently read: no entries matched a supported EXEC script filename. "
                "It stopped instead of treating asset files as scripts.\n"
                + "\n".join(details)
            )
        return found

    @staticmethod
    def _is_exec_entry_name(name: str) -> bool:
        normalized = name.replace("\\", "/")
        stem = PurePosixPath(normalized).stem.casefold()
        return (
            stem == "exec"
            or stem.startswith(("exec_", "exec-"))
            or (stem.startswith("exec") and stem[4:].isdigit())
        )

    @staticmethod
    def _normalize_garbro_entry_name(name: str) -> str | None:
        if not isinstance(name, str) or not name or "\0" in name:
            return None
        normalized = name.replace("\\", "/")
        path = PurePosixPath(normalized)
        windows = PureWindowsPath(normalized)
        if (
            path.is_absolute() or windows.is_absolute() or windows.drive
            or not path.parts or path.as_posix() != normalized
            or any(part in ("", ".", "..") or ":" in part for part in path.parts)
        ):
            return None
        return normalized

    @classmethod
    def _garbro_exec_resources(
        cls,
        root: Path,
        archive_paths: list[str],
        excluded_archive_paths: set[str],
        workspace: Path,
        diagnostics: list[str],
    ) -> list[tuple[str, str, Path, str, bool]]:
        """Use GARbro to read archive-contained Malie EXEC candidates.

        Named EXEC entries are preferred. If an archive has no recognizable EXEC
        name, only a small bounded set of .dat/.bin/.exec entries is probed; the
        native Malie VM parser remains the authority on whether they are scripts.
        """
        resources: list[tuple[str, str, Path, str, bool]] = []
        total_named_bytes = 0
        seen_archives = {item.casefold() for item in excluded_archive_paths}
        for archive_index, relative in enumerate(archive_paths):
            if relative.casefold() in seen_archives:
                continue
            seen_archives.add(relative.casefold())
            try:
                archive_path = _safe_game_file(root, relative)
                report = garbro.inspect_archive(archive_path)
            except Exception as exc:
                diagnostics.append(
                    f"{relative}: GARbro did not validate this candidate ({' '.join(str(exc).split())[:220]})."
                )
                continue

            format_info = report.get("format") if isinstance(report, dict) else None
            format_tag = (
                str(format_info.get("tag") or "unknown")
                if isinstance(format_info, dict) else "unknown"
            )
            raw_entries = report.get("entries") if isinstance(report, dict) else None
            if not isinstance(raw_entries, list):
                diagnostics.append(f"{relative}: GARbro opened the file as {format_tag}, but returned no entry list.")
                continue

            named: list[tuple[str, str, int]] = []
            for item in raw_entries:
                if not isinstance(item, dict):
                    continue
                original_name = item.get("name")
                normalized_name = cls._normalize_garbro_entry_name(original_name)
                if normalized_name is None or not cls._is_exec_entry_name(normalized_name):
                    continue
                try:
                    size = int(item.get("size", 0))
                except (TypeError, ValueError):
                    continue
                if size <= 0 or size > _GARBRO_EXEC_MAX_BYTES:
                    diagnostics.append(
                        f"{relative}::{normalized_name}: named EXEC candidate skipped because its size "
                        f"({size:,} bytes) is outside the Malie parser limit."
                    )
                    continue
                named.append((str(original_name), normalized_name, size))

            selected: list[tuple[str, str, int, bool]] = []
            if named:
                named.sort(key=lambda item: item[1].casefold())
                for original_name, normalized_name, size in named:
                    if len(selected) >= _GARBRO_EXEC_MAX_ENTRIES:
                        diagnostics.append(
                            f"{relative}: GARbro found more than {_GARBRO_EXEC_MAX_ENTRIES} named EXEC entries; "
                            "the remaining entries were not extracted."
                        )
                        break
                    if total_named_bytes + size > _GARBRO_EXEC_MAX_TOTAL_BYTES:
                        diagnostics.append(
                            f"{relative}::{normalized_name}: skipped because the combined GARbro EXEC probe "
                            "reached its 1-GiB safety limit."
                        )
                        continue
                    selected.append((original_name, normalized_name, size, True))
                    total_named_bytes += size
            else:
                opaque: list[tuple[str, str, int]] = []
                for item in raw_entries:
                    if not isinstance(item, dict):
                        continue
                    original_name = item.get("name")
                    normalized_name = cls._normalize_garbro_entry_name(original_name)
                    if normalized_name is None:
                        continue
                    suffix = PurePosixPath(normalized_name).suffix.casefold()
                    if suffix not in {".dat", ".bin", ".exec"}:
                        continue
                    try:
                        size = int(item.get("size", 0))
                    except (TypeError, ValueError):
                        continue
                    if 0 < size <= _GARBRO_OPAQUE_PROBE_MAX_FILE_BYTES:
                        opaque.append((str(original_name), normalized_name, size))
                opaque.sort(key=lambda item: (item[2], item[1].casefold()))
                opaque_total = 0
                for original_name, normalized_name, size in opaque:
                    if len(selected) >= _GARBRO_OPAQUE_PROBE_MAX_FILES:
                        break
                    if opaque_total + size > _GARBRO_OPAQUE_PROBE_MAX_TOTAL_BYTES:
                        continue
                    selected.append((original_name, normalized_name, size, False))
                    opaque_total += size
                if opaque:
                    diagnostics.append(
                        f"{relative}: GARbro opened {format_tag} ({len(raw_entries):,} entries); "
                        f"probing {len(selected)} small opaque .dat/.bin/.exec entries with the Malie VM parser."
                    )
                else:
                    diagnostics.append(
                        f"{relative}: GARbro opened {format_tag} ({len(raw_entries):,} entries), "
                        "but found no named EXEC or small opaque script candidates."
                    )
                if not selected:
                    continue

            output_folder = workspace / f"garbro-{archive_index:04d}"
            try:
                extracted_report = garbro.extract_selected(
                    archive_path, output_folder, [item[0] for item in selected]
                )
            except Exception as exc:
                diagnostics.append(
                    f"{relative}: GARbro recognized {format_tag}, but selected-entry extraction failed "
                    f"({' '.join(str(exc).split())[:220]})."
                )
                continue

            extracted_lookup: dict[str, Path] = {}
            extracted_rows = extracted_report.get("files") if isinstance(extracted_report, dict) else None
            if isinstance(extracted_rows, list):
                for row in extracted_rows:
                    if not isinstance(row, dict):
                        continue
                    member = cls._normalize_garbro_entry_name(str(row.get("name") or ""))
                    output_name = cls._normalize_garbro_entry_name(str(row.get("output") or ""))
                    normalized = output_name or member
                    if normalized is None:
                        continue
                    candidate = output_folder.joinpath(*PurePosixPath(normalized).parts)
                    if candidate.is_file() and not candidate.is_symlink():
                        try:
                            candidate.resolve().relative_to(output_folder.resolve())
                        except ValueError:
                            continue
                        if member:
                            extracted_lookup[member.casefold()] = candidate
                        extracted_lookup[normalized.casefold()] = candidate

            added = 0
            for _original_name, normalized_name, _size, is_named in selected:
                source_exec = extracted_lookup.get(normalized_name.casefold())
                if source_exec is None:
                    source_exec = output_folder.joinpath(*PurePosixPath(normalized_name).parts)
                if not source_exec.is_file() or source_exec.is_symlink():
                    diagnostics.append(
                        f"{relative}::{normalized_name}: GARbro did not produce the expected extracted file."
                    )
                    continue
                try:
                    source_exec.resolve().relative_to(output_folder.resolve())
                except ValueError:
                    diagnostics.append(f"{relative}::{normalized_name}: extracted path failed safety validation.")
                    continue
                resources.append((relative, normalized_name, source_exec, format_tag, is_named))
                added += 1

            diagnostics.append(
                f"{relative}: GARbro validated {format_tag}; extracted {added} candidate "
                f"{'EXEC' if named else 'opaque'} entr{'y' if added == 1 else 'ies'}."
            )
        return resources

    def _parse_exec_to_entries(
        self,
        source_exec: Path,
        resource_path: str,
        locator_prefix: list[Any],
        *,
        exec_context: str = "",
        workspace: Path,
        file_index: int,
    ) -> list[TranslationEntry]:
        rows_path = workspace / f"exec-{file_index:04d}.jsonl"
        report = _run_host(["malie-extract", str(source_exec), str(rows_path)])
        rows = _read_jsonl(rows_path)
        if report.get("rows") is not None and int(report["rows"]) != len(rows):
            raise ValueError("The Malie host row count did not match its JSONL output.")

        entries: list[TranslationEntry] = []
        for row_number, row in enumerate(rows):
            kind, index, source = row.get("kind"), row.get("index"), row.get("source")
            context, tag = row.get("context") or "Malie script text", row.get("tag")
            if (
                kind not in ("dialogue", "data") or not isinstance(index, int)
                or index < 0 or not isinstance(source, str) or not source.strip()
            ):
                raise ValueError(f"Malformed Malie extraction row {row_number + 1} in {resource_path}.")
            locator: list[Any] = [*locator_prefix, kind, index]
            if kind == "data":
                if tag not in ("Name", "Select"):
                    raise ValueError(f"Unexpected Malie data-string role in {resource_path}.")
                locator.append(tag)
            display_context = str(context)
            if exec_context:
                display_context += " · " + exec_context
            entries.append(TranslationEntry.build(source, resource_path, locator, display_context))
        return entries

    def extract(self, root: Path) -> list[TranslationEntry]:
        game_root = root.expanduser().resolve()
        inspection = inspect_malie_game_folder(game_root)
        if inspection.engine != "Malie System":
            raise ValueError("The selected folder does not appear to contain a Malie System game.")

        loose_execs = self._exec_files(game_root)
        profile_scan_details: list[str] = []
        raw_exec_probe_details: list[str] = []
        garbro_scan_details: list[str] = []
        archived_execs = []
        garbro_candidate_paths: list[str] = []
        archive_candidates = list(dict.fromkeys(
            (inspection.data_archives or [])
            + (getattr(inspection, "resource_candidates", None) or [])
        ))
        for relative in archive_candidates:
            try:
                found = self._archives_with_exec(
                    game_root, [relative], fail_if_no_exec=False,
                    profile_diagnostics=profile_scan_details,
                )
            except Exception as exc:
                profile_scan_details.append(
                    f"{relative}: built-in Malie archive reader could not validate it "
                    f"({' '.join(str(exc).split())[:220]})."
                )
                found = []
            if found:
                archived_execs.extend(found)
            else:
                garbro_candidate_paths.append(relative)

        if not loose_execs and not archived_execs:
            opaque_candidates = (
                getattr(inspection, "resource_candidates", None)
                or inspection.data_archives
                or []
            )
            raw_execs, raw_exec_probe_details = self._probe_raw_exec_candidates(
                game_root, opaque_candidates
            )
            loose_execs.extend(raw_execs)

        entries: list[TranslationEntry] = []
        failures: list[str] = []
        with tempfile.TemporaryDirectory(prefix="kotobridge-malie-extract-") as temp_name:
            workspace = Path(temp_name)
            file_index = 0
            for relative, source_path in loose_execs:
                try:
                    parsed = self._parse_exec_to_entries(
                        source_path, relative, ["malie-vm", relative],
                        workspace=workspace, file_index=file_index,
                    )
                    entries.extend(parsed)
                    if not parsed:
                        failures.append(f"{relative}: the Malie VM parser returned no translatable rows.")
                except Exception as exc:
                    failures.append(f"{relative}: {exc}")
                file_index += 1

            for archive_relative, archive, exec_names in archived_execs:
                for internal_path in exec_names:
                    try:
                        exec_bytes = archive.read_entry(internal_path)
                        temp_exec = workspace / f"archive-exec-{file_index:04d}.dat"
                        temp_exec.write_bytes(exec_bytes)
                        parsed = self._parse_exec_to_entries(
                            temp_exec, archive_relative,
                            ["malie-vm-archive", archive_relative, internal_path],
                            exec_context=f"Archive entry: {internal_path}",
                            workspace=workspace, file_index=file_index,
                        )
                        entries.extend(parsed)
                        if not parsed:
                            failures.append(
                                f"{archive_relative}::{internal_path}: the Malie VM parser returned no translatable rows."
                            )
                    except Exception as exc:
                        failures.append(f"{archive_relative}::{internal_path}: {exc}")
                    file_index += 1

            garbro_resources = self._garbro_exec_resources(
                game_root,
                garbro_candidate_paths,
                {relative for relative, _archive, _names in archived_execs},
                workspace,
                garbro_scan_details,
            )
            for archive_relative, internal_path, source_exec, format_tag, is_named in garbro_resources:
                try:
                    parsed = self._parse_exec_to_entries(
                        source_exec, archive_relative,
                        ["malie-vm-garbro-archive", archive_relative, internal_path],
                        exec_context=f"GARbro {format_tag} archive entry: {internal_path}",
                        workspace=workspace, file_index=file_index,
                    )
                    if parsed:
                        entries.extend(parsed)
                    elif is_named:
                        failures.append(
                            f"{archive_relative}::{internal_path}: GARbro extracted a named EXEC, "
                            "but the Malie VM parser found no translatable rows."
                        )
                    else:
                        garbro_scan_details.append(
                            f"{archive_relative}::{internal_path}: the opaque entry was not accepted as a Malie EXEC."
                        )
                except Exception as exc:
                    if is_named:
                        failures.append(f"{archive_relative}::{internal_path}: {exc}")
                    else:
                        garbro_scan_details.append(
                            f"{archive_relative}::{internal_path}: opaque entry rejected by the Malie VM parser "
                            f"({' '.join(str(exc).split())[:180]})."
                        )
                file_index += 1

        if failures:
            if not entries:
                raise RuntimeError("No Malie EXEC resources passed validation:\n\n" + "\n".join(failures))
            raise RuntimeError(
                "Some Malie EXEC resources could not be parsed, so KotoBridge stopped rather than silently "
                "omitting script files:\n\n" + "\n".join(failures)
            )
        if not entries:
            archives = inspection.data_archives or []
            candidates = getattr(inspection, "resource_candidates", None) or []
            if not candidates:
                candidates = list(archives)
            candidate_details: list[str] = []
            for relative in candidates[:18]:
                try:
                    candidate = _safe_game_file(game_root, relative)
                    size = candidate.stat().st_size
                    with candidate.open("rb") as stream:
                        signature = stream.read(16)
                    candidate_details.append(
                        f"  - {relative} ({size:,} bytes; first 16 bytes: {signature.hex(' ') or 'empty'})"
                    )
                except OSError:
                    candidate_details.append(f"  - {relative} (metadata unavailable)")
            resource_report = "\n".join(candidate_details) if candidate_details else "  - No likely .dat/.bin/.lib/.pak resource candidates were inventoried."
            raise ValueError(
                "Malie System was detected from the executable, but KotoBridge could not find a script resource it can currently read.\n\n"
                f"Data directory: {'present' if getattr(inspection, 'has_data_directory', False) else 'not found'}\n"
                f"Loose EXEC-name candidates: {len(loose_execs)}\n"
                f"Archive candidates: {len(archives)}\n\n"
                "KotoBridge first validates loose EXEC files and its native Malie LIB/LIBU readers, then tries the bundled GARbro readers for other archive candidates. GARbro-extracted entries are accepted only when the built-in Malie VM parser returns translatable rows. Small opaque entries are probed only within strict size/count limits. Readable GARbro archives do not automatically gain a safe writer; translated archive write-back is enabled only for formats with a validated KotoBridge writer.\n\n"
                + (
                    "Configured profile checks:\n" + "\n".join(f"  - {item}" for item in profile_scan_details) + "\n\n"
                    if profile_scan_details else ""
                )
                + (
                    "GARbro archive checks:\n" + "\n".join(f"  - {item}" for item in garbro_scan_details) + "\n\n"
                    if garbro_scan_details else ""
                )
                + (
                    "Small raw-EXEC content probe:\n" + "\n".join(f"  - {item}" for item in raw_exec_probe_details) + "\n\n"
                    if raw_exec_probe_details
                    else ""
                )
                + "Resource inventory (names, sizes and signatures only; files were not modified):\n"
                + f"{resource_report}\n\n"
                + _MALIE_PROFILE_DIAGNOSTIC_GUIDANCE + "\n\n"
                + "This means engine detection succeeded but no supported script container has been validated. "
                "Do not rename or replace these files. The report describes the exact checks KotoBridge performed; it does not identify unknown formats."
            )
        return entries

    @staticmethod
    def _write_translation_rows(
        rows_path: Path,
        group: list[tuple[TranslationEntry, str, int, str | None]],
        resource_path: str,
    ) -> int:
        rows: list[dict[str, Any]] = []
        seen: set[tuple[str, int]] = set()
        for entry, kind, index, tag in group:
            key = (kind, index)
            if key in seen:
                raise ValueError(f"Duplicate Malie translation locator in {resource_path}: {key}.")
            seen.add(key)
            item: dict[str, Any] = {
                "kind": kind, "index": index, "source": entry.source, "target": entry.target
            }
            if tag is not None:
                item["tag"] = tag
            rows.append(item)
        rows_path.write_text(
            "".join(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n" for item in rows),
            encoding="utf-8",
        )
        return len(rows)

    def _stage_changed_resources(self, root: Path, output: Path, entries: list[TranslationEntry]) -> list[str]:
        game_root = root.expanduser().resolve()
        output = output.expanduser().resolve()
        if output == game_root or game_root in output.parents or output in game_root.parents:
            raise ValueError("Choose a Malie patch staging folder separate from the original game folder and its parents.")
        if output.exists() and any(output.iterdir()):
            raise FileExistsError(f"Malie patch staging folder must be empty: {output}")

        loose_groups: dict[str, list[tuple[TranslationEntry, str, int, str | None]]] = {}
        archive_groups: dict[str, dict[str, list[tuple[TranslationEntry, str, int, str | None]]]] = {}
        for entry in entries:
            if not entry.target.strip():
                continue
            locator_type, resource_path, internal_path, kind, index, tag = _validate_locator(entry)
            validate_protected_tokens(entry.source, entry.target)
            item = (entry, kind, index, tag)
            if locator_type == "malie-vm":
                loose_groups.setdefault(resource_path, []).append(item)
            elif locator_type == "malie-vm-garbro-archive":
                raise ValueError(
                    "This translation came from a GARbro-readable archive, but KotoBridge does not yet have "
                    "a validated writer for that archive format. Project creation and script extraction are "
                    "supported; game-patch export for this archive remains disabled to protect the original data."
                )
            else:
                assert internal_path is not None
                archive_groups.setdefault(resource_path, {}).setdefault(internal_path, []).append(item)

        if not loose_groups and not archive_groups:
            raise ValueError("There are no translated Malie dialogue, name, or choice rows to export.")

        available_loose = {relative: path for relative, path in self._exec_files(game_root)}
        missing = sorted(set(loose_groups) - set(available_loose))
        if missing:
            raise ValueError("The Malie loose EXEC file list changed since extraction: " + ", ".join(missing[:12]))

        inspection = inspect_malie_game_folder(game_root)
        available_archives = {
            relative: (archive, exec_names)
            for relative, archive, exec_names in self._archives_with_exec(game_root, inspection.data_archives or [])
        }
        missing_archives = sorted(set(archive_groups) - set(available_archives))
        if missing_archives:
            raise ValueError(
                "The Malie archive list changed or no longer contains the expected EXEC entries: "
                + ", ".join(missing_archives[:12])
            )

        output.mkdir(parents=True, exist_ok=True)
        written: list[str] = []
        with tempfile.TemporaryDirectory(prefix="kotobridge-malie-insert-") as temp_name:
            workspace = Path(temp_name)

            for file_index, (relative, group) in enumerate(sorted(loose_groups.items())):
                source_path = _safe_game_file(game_root, relative)
                rows_path = workspace / f"loose-{file_index:04d}.jsonl"
                output_path = output.joinpath(*PurePosixPath(relative).parts)
                output_path.parent.mkdir(parents=True, exist_ok=True)
                row_count = self._write_translation_rows(rows_path, group, relative)
                report = _run_host(["malie-insert", str(source_path), str(rows_path), str(output_path)])
                if int(report.get("rows_applied", -1)) != row_count:
                    raise RuntimeError(f"The Malie host applied an unexpected number of rows for {relative}.")
                if not output_path.is_file() or output_path.is_symlink():
                    raise RuntimeError(f"The Malie host did not create a regular staged EXEC file: {relative}.")
                written.append(relative)

            for archive_index, (archive_relative, internal_groups) in enumerate(sorted(archive_groups.items())):
                source_archive_path = _safe_game_file(game_root, archive_relative)
                current_archive, exec_names = available_archives[archive_relative]
                exec_lookup = {name.casefold() for name in exec_names}
                replacements: dict[str, bytes] = {}
                for exec_index, (internal_path, group) in enumerate(sorted(internal_groups.items())):
                    if internal_path.casefold() not in exec_lookup:
                        raise ValueError(f"Malie archive entry disappeared since extraction: {archive_relative}::{internal_path}")
                    original_exec = current_archive.read_entry(internal_path)
                    temp_exec = workspace / f"archive-original-{archive_index:04d}-{exec_index:04d}.dat"
                    rows_path = workspace / f"archive-{archive_index:04d}-{exec_index:04d}.jsonl"
                    rebuilt_exec = workspace / f"archive-rebuilt-{archive_index:04d}-{exec_index:04d}.dat"
                    temp_exec.write_bytes(original_exec)
                    row_count = self._write_translation_rows(rows_path, group, f"{archive_relative}::{internal_path}")
                    report = _run_host(["malie-insert", str(temp_exec), str(rows_path), str(rebuilt_exec)])
                    if int(report.get("rows_applied", -1)) != row_count:
                        raise RuntimeError(f"The Malie host applied an unexpected number of rows for {archive_relative}::{internal_path}.")
                    if not rebuilt_exec.is_file() or rebuilt_exec.is_symlink():
                        raise RuntimeError(f"The Malie host did not create a regular rebuilt EXEC: {archive_relative}::{internal_path}.")
                    replacements[internal_path] = rebuilt_exec.read_bytes()

                output_archive_path = output.joinpath(*PurePosixPath(archive_relative).parts)
                output_archive_path.parent.mkdir(parents=True, exist_ok=True)
                current_archive.write_rebuilt(output_archive_path, replacements)
                if not output_archive_path.is_file() or output_archive_path.is_symlink():
                    raise RuntimeError(f"The Malie archive writer did not create a regular staged file: {archive_relative}.")
                written.append(archive_relative)

        if not written:
            raise ValueError("No changed Malie EXEC resources were staged.")
        return written

    def export(self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str) -> None:
        game_root = root.expanduser().resolve()
        destination = output.expanduser().resolve()
        if destination == game_root or game_root in destination.parents or destination in game_root.parents:
            raise ValueError("Choose a translated-copy folder separate from (and not above) the original game folder.")
        if destination.exists():
            raise FileExistsError(f"Translated game folder already exists: {destination}")

        with tempfile.TemporaryDirectory(prefix="kotobridge-malie-copy-") as temp_name:
            staging = Path(temp_name) / "changed-resources"
            changed = self._stage_changed_resources(game_root, staging, entries)
            shutil.copytree(game_root, destination)
            for relative in changed:
                source_file = staging.joinpath(*PurePosixPath(relative).parts)
                target_file = destination.joinpath(*PurePosixPath(relative).parts)
                target_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_file, target_file)

    def export_patch_files(self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str) -> list[str]:
        return self._stage_changed_resources(root, output, entries)
