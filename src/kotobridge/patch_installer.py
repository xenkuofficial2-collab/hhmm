from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any


PATCH_INFO_DIR = "_KotoBridge_Patch_Info"
MANIFEST_NAME = f"{PATCH_INFO_DIR}/manifest.json"
INSTALL_NAME = f"{PATCH_INFO_DIR}/INSTALL.txt"
BLOCKED_PATCH_SUFFIXES = {
    ".exe", ".dll", ".sys", ".com", ".bat", ".cmd", ".ps1", ".sh",
    ".msi", ".scr", ".pif", ".hta", ".vbs", ".vbe", ".wsf", ".cpl",
    ".ocx", ".reg", ".lnk", ".app", ".apk", ".jar", ".so", ".dylib",
    ".class", ".py", ".pyc",
}
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_PATCH_TOTAL_BYTES = 2 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class PatchApplyResult:
    files_applied: int
    backup_folder: Path
    target_folder: Path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_zip_member(archive: zipfile.ZipFile, member: str) -> str:
    digest = hashlib.sha256()
    with archive.open(member, "r") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_patch_path(raw_path: Any) -> PurePosixPath:
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        raise ValueError("Patch manifest contains an empty or invalid file path.")
    if "\\" in raw_path:
        raise ValueError(f"Patch file path is not a normalized ZIP path: {raw_path!r}.")
    posix = PurePosixPath(raw_path)
    windows = PureWindowsPath(raw_path)
    if (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or posix.as_posix() != raw_path
        or any(part in ("", ".", "..") for part in posix.parts)
        or any(":" in part or part.endswith((".", " ")) for part in posix.parts)
        or any(part.split(".", 1)[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))} for part in posix.parts)
        or any(any(char in part for char in '<>"|?*') for part in posix.parts)
        or not posix.parts
        or posix.parts[0].casefold() == PATCH_INFO_DIR.casefold()
    ):
        raise ValueError(f"Unsafe patch path rejected: {raw_path!r}.")
    if Path(posix.name).suffix.lower() in BLOCKED_PATCH_SUFFIXES:
        raise ValueError(f"Patch contains a blocked executable or launcher file: {raw_path}.")
    return posix


def _read_and_validate_archive(archive: zipfile.ZipFile) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    infos = archive.infolist()
    names = [item.filename for item in infos]
    if len(names) != len(set(names)):
        raise ValueError("Patch ZIP contains duplicate file names.")
    if MANIFEST_NAME not in names:
        raise ValueError("This ZIP does not contain a KotoBridge game-patch manifest.")
    if any(item.is_dir() for item in infos):
        raise ValueError("Patch ZIP contains unexpected directory entries.")

    for item in infos:
        mode = (item.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode):
            raise ValueError("Patch ZIP contains a symbolic link, which is not allowed.")

    manifest_info = archive.getinfo(MANIFEST_NAME)
    if manifest_info.file_size > MAX_MANIFEST_BYTES:
        raise ValueError("Patch manifest is too large to be trusted.")
    try:
        manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read the patch manifest: {exc}") from exc

    if not isinstance(manifest, dict) or manifest.get("format") != "KotoBridge Game Patch" or manifest.get("schema_version") != 1:
        raise ValueError("Unsupported KotoBridge game-patch format or schema version.")
    rows = manifest.get("files")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Patch manifest contains no files.")
    if manifest.get("file_count") != len(rows):
        raise ValueError("Patch manifest file count does not match its file list.")

    expected_paths: set[str] = set()
    total_size = 0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Patch manifest contains an invalid file entry.")
        path = _safe_patch_path(row.get("path"))
        normalized = path.as_posix()
        if normalized in expected_paths:
            raise ValueError(f"Patch manifest contains a duplicate path: {normalized}.")
        expected_paths.add(normalized)
        for hash_name in ("sha256", "original_sha256"):
            value = row.get(hash_name)
            if hash_name == "original_sha256" and value is None:
                continue
            if not isinstance(value, str) or len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value.lower()):
                raise ValueError(f"Patch manifest has an invalid {hash_name} for {normalized}.")
        if normalized not in names:
            raise ValueError(f"Patch file is missing from the ZIP: {normalized}.")
        info = archive.getinfo(normalized)
        total_size += info.file_size
        if total_size > MAX_PATCH_TOTAL_BYTES:
            raise ValueError("Patch ZIP expands beyond the maximum supported size.")
        actual_hash = _sha256_zip_member(archive, normalized)
        if actual_hash.lower() != row["sha256"].lower():
            raise ValueError(f"Patch file checksum does not match its manifest: {normalized}.")

    allowed_meta = {MANIFEST_NAME, INSTALL_NAME}
    actual = set(names)
    if actual - expected_paths - allowed_meta:
        extras = sorted(actual - expected_paths - allowed_meta)
        raise ValueError(f"Patch ZIP contains unexpected files: {', '.join(extras[:5])}.")
    if INSTALL_NAME not in actual:
        raise ValueError("Patch ZIP is missing its installation notes.")
    return manifest, rows


def _safe_target_path(root: Path, relative: PurePosixPath) -> Path:
    candidate = root.joinpath(*relative.parts)
    current = root
    for part in relative.parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"The game folder contains a symbolic-link directory along {relative.as_posix()}.")
    if candidate.is_symlink():
        raise ValueError(f"The game folder contains a symbolic link for {relative.as_posix()}.")
    try:
        candidate.resolve(strict=False).relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"Patch path escapes the selected game folder: {relative.as_posix()}.") from exc
    return candidate


def _default_backup_path(target: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return target.parent / f"{target.name}_KotoBridge_Backup_{stamp}"


def apply_game_patch_zip(
    patch_path: Path,
    target_game: Path,
    backup_folder: Path | None = None,
) -> PatchApplyResult:
    """Verify and apply a KotoBridge ZIP patch, backing up every overwritten file.

    The selected game folder is modified only after every archive path, file
    checksum, and original-game checksum has passed validation. A rollback is
    attempted automatically if a write fails partway through.
    """
    patch_path = patch_path.expanduser().resolve()
    target = target_game.expanduser().resolve()
    if not patch_path.is_file():
        raise ValueError("Choose an existing KotoBridge patch ZIP.")
    if not target.is_dir():
        raise ValueError("Choose the original game folder to patch.")
    if patch_path.is_relative_to(target):
        raise ValueError("Keep the patch ZIP outside the game folder while applying it.")

    try:
        with zipfile.ZipFile(patch_path, "r") as archive:
            manifest, rows = _read_and_validate_archive(archive)
            plan: list[tuple[dict[str, Any], PurePosixPath, Path, bool]] = []
            for row in rows:
                relative = _safe_patch_path(row.get("path"))
                destination = _safe_target_path(target, relative)
                original_hash = row.get("original_sha256")
                existed = destination.is_file()
                if original_hash is None:
                    if destination.exists():
                        raise ValueError(f"The target game already has a file that this patch expects to add: {relative.as_posix()}.")
                else:
                    if not existed or _sha256_file(destination).lower() != original_hash.lower():
                        raise ValueError(
                            f"The selected game does not match the patch's expected original version at {relative.as_posix()}. "
                            "No files were changed."
                        )
                plan.append((row, relative, destination, existed))

            backup = backup_folder.expanduser().resolve() if backup_folder else _default_backup_path(target)
            if backup == target or target in backup.parents or backup in target.parents:
                raise ValueError("The backup folder must be separate from the game folder.")
            if backup.exists():
                raise FileExistsError(f"Backup folder already exists: {backup}")
            backup.mkdir(parents=True, exist_ok=False)
            backup_rows: list[dict[str, Any]] = []
            for row, relative, destination, existed in plan:
                backup_rows.append({"path": relative.as_posix(), "existed": existed})
                if existed:
                    backup_file = backup.joinpath(*relative.parts)
                    backup_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(destination, backup_file)
            (backup / "backup_manifest.json").write_text(
                json.dumps({"target_folder": str(target), "files": backup_rows}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

            applied: list[tuple[PurePosixPath, Path, bool]] = []
            try:
                for row, relative, destination, existed in plan:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    fd, temp_name = tempfile.mkstemp(prefix=".kotobridge-patch-", suffix=".tmp", dir=destination.parent)
                    os.close(fd)
                    temp_path = Path(temp_name)
                    try:
                        digest = hashlib.sha256()
                        with archive.open(relative.as_posix(), "r") as source_stream, temp_path.open("wb") as output_stream:
                            for chunk in iter(lambda: source_stream.read(1024 * 1024), b""):
                                digest.update(chunk)
                                output_stream.write(chunk)
                        if digest.hexdigest().lower() != row["sha256"].lower():
                            raise ValueError(f"Patch file changed while being applied: {relative.as_posix()}.")
                        os.replace(temp_path, destination)
                    finally:
                        if temp_path.exists():
                            temp_path.unlink()
                    applied.append((relative, destination, existed))
            except Exception:
                for relative, destination, existed in reversed(applied):
                    backup_file = backup.joinpath(*relative.parts)
                    if existed and backup_file.is_file():
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(backup_file, destination)
                    elif not existed and destination.exists():
                        destination.unlink()
                raise

            return PatchApplyResult(len(applied), backup, target)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Could not open the patch ZIP: {exc}") from exc
