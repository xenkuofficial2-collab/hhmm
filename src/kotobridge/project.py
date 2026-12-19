from __future__ import annotations

import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from kotobridge.engines import detect_engine
from kotobridge.file_formats import export_strings_file, scan_strings_file
from kotobridge.models import TranslationEntry
from kotobridge.patch_installer import BLOCKED_PATCH_SUFFIXES


class Project:
    def __init__(
        self,
        game_folder: Path,
        engine_id: str,
        engine_name: str,
        entries: list[TranslationEntry],
        source_file: Path | None = None,
        glossary: dict[str, str] | None = None,
        style_notes: str = "",
        project_name: str | None = None,
        source_language: str = "JA",
        target_language: str = "EN-US",
    ):
        self.game_folder = game_folder.resolve()
        self.engine_id = engine_id
        self.engine_name = engine_name
        self.entries = entries
        self.source_file = source_file.resolve() if source_file else None
        self.glossary = dict(glossary or {})
        self.style_notes = style_notes
        default_name = self.source_file.stem if self.source_file else self.game_folder.name
        self.project_name = (project_name or default_name or "Translation project").strip()
        self.source_language = source_language or "JA"
        self.target_language = target_language or "EN-US"

    @classmethod
    def scan(
        cls,
        folder: Path,
        engine_id: str | None = None,
        *,
        project_name: str | None = None,
        source_language: str = "JA",
        target_language: str = "EN-US",
    ) -> "Project":
        root = folder.expanduser().resolve()
        if not root.is_dir():
            raise ValueError("Select a valid game folder.")
        adapter = detect_engine(root, engine_id)
        if adapter is None:
            raise ValueError(
                "No built-in visual-novel engine or script format was detected. You can still import CSV/JSON string tables. "
                "For ambiguous formats such as .txt or .bin, choose the matching engine explicitly."
            )
        entries = adapter.extract(root)
        return cls(
            root, adapter.engine_id, adapter.display_name, entries,
            project_name=project_name,
            source_language=source_language,
            target_language=target_language,
        )

    @classmethod
    def scan_file(
        cls,
        path: Path,
        *,
        project_name: str | None = None,
        source_language: str = "JA",
        target_language: str = "EN-US",
    ) -> "Project":
        source_file = path.expanduser().resolve()
        file_format, entries = scan_strings_file(source_file)
        display = "CSV strings file" if file_format == "file-csv" else "JSON strings file"
        return cls(
            source_file.parent, file_format, display, entries, source_file,
            project_name=project_name,
            source_language=source_language,
            target_language=target_language,
        )

    def save(self, path: Path) -> None:
        payload: dict[str, Any] = {
            "schema_version": 1,
            "game_folder": str(self.game_folder),
            "engine_id": self.engine_id,
            "engine_name": self.engine_name,
            "project_name": self.project_name,
            "source_language": self.source_language,
            "target_language": self.target_language,
            "source_file": str(self.source_file) if self.source_file else None,
            "glossary": self.glossary,
            "style_notes": self.style_notes,
            "entries": [entry.to_dict() for entry in self.entries],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        # Compact JSON is several times faster to write than indent=2 for tens of thousands of
        # lines, and writing to a temp file first means a crash or full disk can no longer
        # leave a half-written project behind.
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        temp = path.with_name(path.name + ".tmp")
        try:
            with temp.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            if temp.exists():
                try:
                    temp.unlink()
                except OSError:
                    pass
        self._write_summary(path)

    # ---- lightweight summary so the Projects page never has to parse every project ----
    @staticmethod
    def summary_path(path: Path) -> Path:
        return path.with_name(path.name + ".meta")

    def summary(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "engine_name": self.engine_name,
            "source_language": self.source_language,
            "target_language": self.target_language,
            "game_folder": str(self.game_folder),
            "total": len(self.entries),
            "pending": sum(1 for entry in self.entries if not entry.target.strip()),
        }

    def _write_summary(self, path: Path) -> None:
        try:
            self.summary_path(path).write_text(
                json.dumps(self.summary(), ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    @classmethod
    def read_summary(cls, path: Path) -> dict[str, Any]:
        """Fast project info for lists. Falls back to a full load once and caches the result."""
        meta = cls.summary_path(path)
        try:
            if meta.exists() and meta.stat().st_mtime_ns >= path.stat().st_mtime_ns - 2_000_000_000:
                data = json.loads(meta.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "total" in data:
                    return data
        except (OSError, ValueError):
            pass
        project = cls.load(path)
        project._write_summary(path)
        return project.summary()

    @classmethod
    def load(cls, path: Path) -> "Project":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != 1:
            raise ValueError("This project file uses an unsupported schema version.")
        return cls(
            Path(payload["game_folder"]),
            payload["engine_id"],
            payload["engine_name"],
            [TranslationEntry.from_dict(item) for item in payload["entries"]],
            Path(payload["source_file"]) if payload.get("source_file") else None,
            payload.get("glossary", {}),
            payload.get("style_notes", ""),
            payload.get("project_name"),
            payload.get("source_language", "JA"),
            payload.get("target_language", "EN-US"),
        )


    def export_patch(self, patch_path: Path, target_language: str = "EN-US") -> Path:
        """Write a translation-only patch. No game files or executable content are included."""
        patch_path = patch_path.expanduser().resolve()
        translated = [
            entry for entry in self.entries
            if entry.target.strip() and entry.status != "excluded"
        ]
        if not translated:
            raise ValueError("There are no translated entries to package.")
        payload = {
            "format": "KotoBridge Translation Patch",
            "schema_version": 1,
            "engine_id": self.engine_id,
            "engine_name": self.engine_name,
            "target_language": target_language,
            "entry_count": len(translated),
            "entries": [
                {
                    "entry_id": entry.entry_id,
                    "file": entry.file,
                    "locator": entry.locator or [],
                    "source": entry.source,
                    "target": entry.target,
                    "context": entry.context,
                }
                for entry in translated
            ],
        }
        patch_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(patch_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "manifest.json",
                json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        return patch_path

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def export_game_patch(self, patch_path: Path, target_language: str = "EN-US") -> tuple[Path, int]:
        """Build a delta ZIP from adapter-written files, without copying game assets.

        Only files that the active engine adapter actually patches are staged
        and hashed. This keeps patch generation fast for large games with many
        gigabytes of unchanged images, audio, or video.
        """
        if self.source_file is not None:
            raise ValueError("An installable game patch requires a detected game folder, not a standalone CSV/JSON file.")
        source = self.game_folder.resolve()
        if not source.is_dir():
            raise ValueError("The original game folder is no longer available.")
        patch_path = patch_path.expanduser().resolve()
        if patch_path.is_relative_to(source):
            raise ValueError("Save the installable patch ZIP outside the original game folder.")
        if patch_path.exists():
            raise FileExistsError(f"Patch archive already exists: {patch_path}")
        patch_path.parent.mkdir(parents=True, exist_ok=True)
        adapter = self._get_game_adapter()

        with tempfile.TemporaryDirectory(prefix="kotobridge-patch-build-") as temp_name:
            patch_files_root = Path(temp_name) / "changed-files"
            candidate_names = adapter.export_patch_files(
                source, patch_files_root, self.entries, target_language
            )
            rows: list[dict[str, Any]] = []
            changed_files: list[tuple[str, Path]] = []
            for raw_name in sorted(set(candidate_names)):
                if not isinstance(raw_name, str) or "\\" in raw_name:
                    raise ValueError(f"Engine adapter returned an unsafe patch path: {raw_name!r}.")
                relative = PurePosixPath(raw_name)
                windows_path = PureWindowsPath(raw_name)
                if (
                    not raw_name
                    or relative.is_absolute()
                    or windows_path.is_absolute()
                    or windows_path.drive
                    or relative.as_posix() != raw_name
                    or ".." in relative.parts
                    or any(":" in part or part.endswith((".", " ")) for part in relative.parts)
                    or any(part.split(".", 1)[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))} for part in relative.parts)
                    or any(any(char in part for char in '<>"|?*') for part in relative.parts)
                    or not relative.parts
                ):
                    raise ValueError(f"Engine adapter returned an unsafe patch path: {raw_name!r}.")
                if relative.parts[0].casefold() == "_kotobridge_patch_info":
                    raise ValueError("An engine adapter attempted to write reserved patch metadata.")

                if Path(relative.name).suffix.lower() in BLOCKED_PATCH_SUFFIXES:
                    continue
                patched_file = patch_files_root.joinpath(*relative.parts)
                current_staged = patch_files_root
                for component in relative.parts[:-1]:
                    current_staged = current_staged / component
                    if current_staged.is_symlink():
                        raise ValueError(f"The engine adapter created a symbolic-link directory in patch staging: {raw_name}.")
                if patched_file.is_symlink() or not patched_file.is_file():
                    raise ValueError(f"The engine adapter did not create a regular patch file: {raw_name}.")
                try:
                    patched_file.resolve().relative_to(patch_files_root.resolve())
                except ValueError as exc:
                    raise ValueError(f"An exported file escaped the patch staging folder: {raw_name}.") from exc

                original = source
                for component in relative.parts:
                    original = original / component
                    if original.is_symlink():
                        raise ValueError(f"The original game contains a symbolic link along {raw_name}; patching it is not safe.")
                if original.exists() and not original.is_file():
                    raise ValueError(f"The patch target is not a regular file: {raw_name}.")
                patched_hash = self._sha256(patched_file)
                original_hash = self._sha256(original) if original.is_file() else None
                if patched_hash == original_hash:
                    continue
                rows.append({
                    "path": raw_name,
                    "sha256": patched_hash,
                    "original_sha256": original_hash,
                })
                changed_files.append((raw_name, patched_file))

            if not changed_files:
                raise ValueError("The translated export did not modify any patchable game files.")

            manifest = {
                "format": "KotoBridge Game Patch",
                "schema_version": 1,
                "engine_id": self.engine_id,
                "engine_name": self.engine_name,
                "target_language": target_language,
                "file_count": len(rows),
                "files": rows,
            }
            info = (
                "KotoBridge game patch\n"
                "======================\n\n"
                f"Engine: {self.engine_name}\n"
                f"Target language: {target_language}\n"
                f"Changed files: {len(rows)}\n\n"
                "INSTALLATION\n"
                "1. Back up the matching game before installing this patch.\n"
                "2. Use KotoBridge's Patch > Apply installable ZIP patch command, or extract the files into the game's root folder.\n"
                "3. Keep the backup until you have tested the translated game.\n\n"
                "This archive contains only changed patchable game data, not the original game, executables, audio, or artwork.\n"
            )
            fd, temporary_name = tempfile.mkstemp(
                prefix=f".{patch_path.name}.", suffix=".tmp", dir=patch_path.parent
            )
            os.close(fd)
            temporary_patch = Path(temporary_name)
            try:
                with zipfile.ZipFile(temporary_patch, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr(
                        "_KotoBridge_Patch_Info/manifest.json",
                        json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                    )
                    archive.writestr("_KotoBridge_Patch_Info/INSTALL.txt", info.encode("utf-8"))
                    for rel_name, patched_file in changed_files:
                        archive.write(patched_file, arcname=rel_name)
                os.replace(temporary_patch, patch_path)
            finally:
                if temporary_patch.exists():
                    temporary_patch.unlink()
        return patch_path, len(changed_files)

    def apply_patch(self, patch_path: Path) -> tuple[int, int]:
        """Merge a translation-only patch into this project's exact matching entries."""
        patch_path = patch_path.expanduser().resolve()
        if not patch_path.is_file():
            raise ValueError("Choose an existing .kbpatch file.")
        try:
            with zipfile.ZipFile(patch_path, "r") as archive:
                names = archive.namelist()
                if names != ["manifest.json"]:
                    raise ValueError("This patch contains unexpected files. Only a manifest is accepted.")
                info = archive.getinfo("manifest.json")
                if info.file_size > 25 * 1024 * 1024:
                    raise ValueError("Patch manifest is unexpectedly large.")
                payload = json.loads(archive.read("manifest.json").decode("utf-8"))
        except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read this KotoBridge patch: {exc}") from exc

        if payload.get("format") != "KotoBridge Translation Patch" or payload.get("schema_version") != 1:
            raise ValueError("Unsupported KotoBridge patch format or version.")
        if payload.get("engine_id") != self.engine_id:
            raise ValueError(
                f"This patch is for {payload.get('engine_name', payload.get('engine_id'))}, "
                f"but the current project is {self.engine_name}."
            )
        rows = payload.get("entries")
        if not isinstance(rows, list):
            raise ValueError("Patch entries are missing or invalid.")

        by_id = {entry.entry_id: entry for entry in self.entries}
        matched = 0
        unmatched = 0
        for row in rows:
            if not isinstance(row, dict):
                unmatched += 1
                continue
            entry = by_id.get(str(row.get("entry_id", "")))
            if entry is None:
                unmatched += 1
                continue
            if (
                entry.source != row.get("source")
                or entry.file != row.get("file")
                or (entry.locator or []) != row.get("locator", [])
            ):
                unmatched += 1
                continue
            target = row.get("target")
            if not isinstance(target, str):
                unmatched += 1
                continue
            entry.target = target
            entry.status = "translated" if target.strip() else "untranslated"
            matched += 1
        if matched == 0:
            raise ValueError("None of this patch's lines match the opened game version.")
        return matched, unmatched

    def _get_game_adapter(self):
        adapter = detect_engine(self.game_folder, self.engine_id)
        if adapter is None or adapter.engine_id != self.engine_id:
            raise ValueError("The original game folder changed or the engine can no longer be detected with the same backend.")
        return adapter

    def export(self, output: Path, target_language: str) -> None:
        if self.source_file is not None:
            export_strings_file(self.source_file, output, self.entries, self.engine_id)
            return
        adapter = self._get_game_adapter()
        adapter.export(self.game_folder, output, self.entries, target_language)
