from __future__ import annotations

import codecs
import shutil
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from kotobridge.engines.base import EngineAdapter
from kotobridge.engines.xp3 import Xp3Archive, Xp3ArchiveError
from kotobridge.models import TranslationEntry
from kotobridge.placeholders import validate_protected_tokens


def _decode_script(raw: bytes, label: str) -> tuple[str, str, str]:
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig"), "utf-8-sig", "utf-8-sig"
    if raw.startswith(codecs.BOM_UTF16_LE):
        return raw.decode("utf-16"), "utf-16", "utf-16"
    if raw.startswith(codecs.BOM_UTF16_BE):
        return raw.decode("utf-16"), "utf-16", "utf-16"
    for encoding in ("utf-8", "cp932", "gbk"):
        try:
            return raw.decode(encoding), encoding, encoding
        except UnicodeDecodeError:
            continue
    raise ValueError(f"Could not safely identify the text encoding of {label}.")


def _read_script(path: Path) -> tuple[str, str, str]:
    return _decode_script(path.read_bytes(), path.name)


def _has_visible_text(line: str) -> bool:
    """True when a KAG line has text outside [tag] control segments."""
    outside = []
    in_tag = False
    for char in line:
        if char == "[":
            in_tag = True
            continue
        if char == "]" and in_tag:
            in_tag = False
            continue
        if not in_tag:
            outside.append(char)
    visible = "".join(outside).strip()
    return any(
        ch.isalnum()
        or "\u3040" <= ch <= "\u30ff"
        or "\u3400" <= ch <= "\u9fff"
        for ch in visible
    )


def _safe_game_relative(relative: str) -> str:
    posix = PurePosixPath(relative)
    windows = PureWindowsPath(relative)
    if (
        not relative
        or "\\" in relative
        or posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or posix.as_posix() != relative
        or not posix.parts
        or any(part in ("", ".", "..") for part in posix.parts)
    ):
        raise ValueError(f"Unsafe KAG resource path: {relative!r}.")
    return relative


class KagAdapter(EngineAdapter):
    engine_id = "kirikiri-kag-loose"
    display_name = "Kirikiri / KAG"

    @classmethod
    def _script_files(cls, root: Path) -> list[Path]:
        preferred = [root / "data" / "scenario", root / "scenario", root / "Scenario"]
        files: list[Path] = []
        for folder in preferred:
            if folder.is_dir():
                files.extend(folder.rglob("*.ks"))
        if not files:
            # Some games put loose KAG scripts directly in a Scripts/ folder.
            for folder in (root / "Scripts", root / "scripts"):
                if folder.is_dir():
                    files.extend(folder.rglob("*.ks"))
        return sorted(set(p for p in files if p.is_file() and not p.is_symlink()))

    @classmethod
    def _xp3_archives(cls, root: Path) -> list[tuple[str, Path]]:
        found: list[tuple[str, Path]] = []
        for folder in (root, root / "data"):
            if not folder.is_dir():
                continue
            for path in folder.glob("*.xp3"):
                if path.is_file() and not path.is_symlink():
                    relative = path.relative_to(root).as_posix()
                    found.append((relative, path))
        return sorted(found, key=lambda item: item[0].casefold())

    @classmethod
    def _archives_with_scripts(cls, root: Path):
        found = []
        for relative, path in cls._xp3_archives(root):
            try:
                archive = Xp3Archive.open(path)
            except Xp3ArchiveError:
                continue
            scripts = archive.script_entries(".ks")
            if scripts:
                found.append((relative, archive, scripts))
        return found

    @classmethod
    def has_packed_scripts(cls, root: Path) -> bool:
        return bool(cls._archives_with_scripts(root))

    @classmethod
    def _has_xp3(cls, root: Path) -> bool:
        # Compatibility hook used by the TyranoScript subclass: TyranoBuilder
        # games with any XP3 bundle must not be claimed by the loose KAG parser.
        return bool(cls._xp3_archives(root))

    @classmethod
    def detect(cls, root: Path) -> bool:
        # Let the more specific Tyrano adapter claim TyranoBuilder layouts.
        if (root / "tyrano" / "tyrano.js").is_file():
            return False
        return bool(cls._script_files(root) or cls._archives_with_scripts(root))

    @staticmethod
    def _extract_text_entries(
        raw: bytes,
        display_name: str,
        locator_prefix: list,
    ) -> list[TranslationEntry]:
        text, encoding, _write_encoding = _decode_script(raw, display_name)
        entries: list[TranslationEntry] = []
        in_script_block = False
        speaker = ""
        for line_no, line in enumerate(text.splitlines()):
            stripped = line.strip()
            lower = stripped.lower()
            if "[iscript" in lower:
                in_script_block = True
            if in_script_block:
                if "[endscript" in lower:
                    in_script_block = False
                continue
            if not stripped or stripped.startswith((";", "//", "*", "@")):
                continue
            if stripped.startswith("#") and "[" not in stripped:
                speaker = stripped[1:].strip()
                continue
            if not _has_visible_text(line):
                continue
            entries.append(TranslationEntry.build(
                line,
                display_name,
                [*locator_prefix, line_no],
                f"KAG dialogue{(' · ' + speaker) if speaker else ''} · {encoding}",
            ))
        return entries

    def extract(self, root: Path) -> list[TranslationEntry]:
        files = self._script_files(root)
        archives = self._archives_with_scripts(root)
        if not files and not archives:
            raise ValueError("No loose KAG .ks scripts or supported XP3 scenario entries were found.")

        entries: list[TranslationEntry] = []
        for path in files:
            rel = path.relative_to(root).as_posix()
            entries.extend(self._extract_text_entries(
                path.read_bytes(), rel, ["kag-line"]
            ))

        for archive_relative, archive, internal_paths in archives:
            for internal_path in internal_paths:
                raw = archive.read_entry(internal_path)
                display_name = f"{archive_relative}::{internal_path}"
                entries.extend(self._extract_text_entries(
                    raw, display_name,
                    ["kag-xp3-line", archive_relative, internal_path],
                ))

        if not entries:
            raise ValueError("KAG resources were found, but no dialogue lines outside tags were detected.")
        return entries

    @staticmethod
    def _patch_script_bytes(
        original: bytes,
        file_entries: list[TranslationEntry],
        display_name: str,
    ) -> bytes:
        text, _read_encoding, write_encoding = _decode_script(original, display_name)
        lines = text.splitlines(keepends=True)
        by_line = {int(item.locator[-1]): item for item in file_entries}
        for line_no, entry in by_line.items():
            if line_no < 0 or line_no >= len(lines):
                raise ValueError(f"Source changed since extraction: {display_name}:{line_no + 1}")
            old = lines[line_no]
            old_body = old.rstrip("\r\n")
            if old_body != entry.source:
                raise ValueError(f"Source text changed since extraction: {display_name}:{line_no + 1}")
            if "\n" in entry.target or "\r" in entry.target:
                raise ValueError(f"A KAG translation must stay on one script line: {display_name}:{line_no + 1}")
            validate_protected_tokens(entry.source, entry.target)
            if (
                entry.target.lstrip().startswith(("*", "@", ";"))
                and not entry.source.lstrip().startswith(("*", "@", ";"))
            ):
                raise ValueError(f"The translation starts with a KAG command marker: {display_name}:{line_no + 1}")
            newline = old[len(old_body):]
            lines[line_no] = entry.target + newline
        try:
            return "".join(lines).encode(write_encoding, errors="strict")
        except UnicodeEncodeError as exc:
            raise ValueError(
                f"The translation for {display_name} contains characters that cannot be represented in {write_encoding}. "
                "Choose a compatible English font/encoding strategy before exporting."
            ) from exc

    @staticmethod
    def _group_entries(entries: list[TranslationEntry]):
        loose_groups: dict[str, list[TranslationEntry]] = {}
        archive_groups: dict[str, dict[str, list[TranslationEntry]]] = {}
        for entry in entries:
            if not entry.target.strip() or not entry.locator:
                continue
            if entry.locator[0] == "kag-line" and len(entry.locator) == 2:
                relative = _safe_game_relative(entry.file)
                loose_groups.setdefault(relative, []).append(entry)
            elif entry.locator[0] == "kag-xp3-line" and len(entry.locator) == 4:
                archive_relative = _safe_game_relative(str(entry.locator[1]))
                internal_path = str(entry.locator[2])
                if not internal_path or "\\" in internal_path or ".." in PurePosixPath(internal_path).parts:
                    raise ValueError(f"Unsafe XP3 internal path: {internal_path!r}.")
                archive_groups.setdefault(archive_relative, {}).setdefault(internal_path, []).append(entry)
        return loose_groups, archive_groups

    def export_patch_files(
        self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str
    ) -> list[str]:
        source = root.expanduser().resolve()
        destination = output.expanduser().resolve()
        if destination == source or source in destination.parents or destination in source.parents:
            raise ValueError("Choose a KAG patch staging folder separate from the original game folder.")
        if destination.exists() and any(destination.iterdir()):
            raise FileExistsError(f"KAG patch staging folder must be empty: {destination}")
        destination.mkdir(parents=True, exist_ok=True)

        loose_groups, archive_groups = self._group_entries(entries)
        if not loose_groups and not archive_groups:
            raise ValueError("There are no translated KAG dialogue lines to export.")

        written: list[str] = []
        for relative, file_entries in loose_groups.items():
            source_path = source.joinpath(*PurePosixPath(relative).parts)
            current = source
            for part in PurePosixPath(relative).parts:
                current = current / part
                if current.is_symlink():
                    raise ValueError(f"KAG source path contains a symbolic link: {relative}.")
            if not source_path.is_file():
                raise ValueError(f"KAG source file disappeared: {relative}.")
            patched = self._patch_script_bytes(
                source_path.read_bytes(), file_entries, relative
            )
            output_path = destination.joinpath(*PurePosixPath(relative).parts)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_bytes(patched)
            written.append(relative)

        for archive_relative, file_groups in archive_groups.items():
            archive_path = source.joinpath(*PurePosixPath(archive_relative).parts)
            current = source
            for part in PurePosixPath(archive_relative).parts:
                current = current / part
                if current.is_symlink():
                    raise ValueError(f"XP3 archive path contains a symbolic link: {archive_relative}.")
            if not archive_path.is_file():
                raise FileNotFoundError(f"KAG XP3 archive disappeared: {archive_relative}.")
            archive = Xp3Archive.open(archive_path)
            expected = {name.casefold() for name in archive.files}
            replacements: dict[str, bytes] = {}
            for internal_path, file_entries in file_groups.items():
                if internal_path.casefold() not in expected:
                    raise ValueError(
                        f"XP3 script entry disappeared since extraction: {archive_relative}::{internal_path}"
                    )
                original = archive.read_entry(internal_path)
                display_name = f"{archive_relative}::{internal_path}"
                replacements[internal_path] = self._patch_script_bytes(
                    original, file_entries, display_name
                )
            output_path = destination.joinpath(*PurePosixPath(archive_relative).parts)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            archive.write_rebuilt(output_path, replacements)
            written.append(archive_relative)

        if not written:
            raise ValueError("No changed KAG resources were staged.")
        return written

    def export(
        self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str
    ) -> None:
        source = root.expanduser().resolve()
        destination = output.expanduser().resolve()
        if destination == source or source in destination.parents or destination in source.parents:
            raise ValueError("Choose an output folder separate from (and not above) the original game folder.")
        if destination.exists():
            raise FileExistsError(f"Output folder already exists: {destination}")

        with tempfile.TemporaryDirectory(prefix="kotobridge-kag-patch-") as temp_name:
            staging = Path(temp_name) / "changed-files"
            changed = self.export_patch_files(source, staging, entries, target_language)
            shutil.copytree(source, destination)
            for relative in changed:
                src = staging.joinpath(*PurePosixPath(relative).parts)
                dst = destination.joinpath(*PurePosixPath(relative).parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
