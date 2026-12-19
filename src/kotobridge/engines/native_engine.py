from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from kotobridge.engines.base import EngineAdapter
from kotobridge.models import TranslationEntry
from kotobridge.placeholders import validate_protected_tokens


@dataclass(frozen=True, slots=True)
class NativeEngineDefinition:
    engine_id: str
    display_name: str
    extension: str
    exact_file_name: str | None = None
    ambiguous: bool = False


ENGINE_DEFINITIONS: tuple[NativeEngineDefinition, ...] = (
    NativeEngineDefinition("advhd", "AdvHD", ".ws2"),
    NativeEngineDefinition("arc-game-engine", "ArcGameEngine", ".bin", ambiguous=True),
    NativeEngineDefinition("artemis-asb", "Artemis ASB", ".asb"),
    NativeEngineDefinition("artemis-ast", "Artemis AST", ".ast"),
    NativeEngineDefinition("artemis-text", "Artemis text scripts", ".art"),
    NativeEngineDefinition("ethornell", "Buriko General Interpreter / Ethornell", ".bgi"),
    NativeEngineDefinition("catsystem2", "CatSystem2", ".cst"),
    NativeEngineDefinition("cyberworks", "Cyberworks C,system", ".a0"),
    NativeEngineDefinition("kaguya", "KaGuYa", ".dat", "message.dat"),
    NativeEngineDefinition("kirikiri-ks", "KiriKiri KAG", ".ks"),
    NativeEngineDefinition("kirikiri-soc", "KiriKiri SOC", ".soc"),
    NativeEngineDefinition("kirikiri-ks-text", "KiriKiri KAG text scripts", ".txt", ambiguous=True),
    NativeEngineDefinition("artemis-text-txt", "Artemis text scripts (.txt)", ".txt", ambiguous=True),
    NativeEngineDefinition("kirikiri-tjs", "KiriKiri TJS", ".tjs", ambiguous=False),
    NativeEngineDefinition("majiro", "Majiro", ".mjo"),
    NativeEngineDefinition("musica", "Musica", ".sc"),
    NativeEngineDefinition("mware", "Mware", ".nut"),
    NativeEngineDefinition("propeller", "Propeller / Stuff Script", ".msc"),
    NativeEngineDefinition("qlie", "Qlie", ".s"),
    NativeEngineDefinition("reallive", "RealLive", ".txt", ambiguous=True),
    NativeEngineDefinition("renpy", "Ren'Py", ".rpy"),
    NativeEngineDefinition("shsystem", "ShSystem", ".hst"),
    NativeEngineDefinition("silkys-map", "Silky's / AI6WIN MAP", ".map"),
    NativeEngineDefinition("silkys-mes", "Silky's / AI6WIN MES", ".mes"),
    NativeEngineDefinition("softpal", "Softpal", ".src", "script.src"),
    NativeEngineDefinition("systemnnn-dev", "SystemNNN development", ".nnn"),
    NativeEngineDefinition("systemnnn-release", "SystemNNN release", ".spt"),
    NativeEngineDefinition("tmrhiro-code", "TmrHiroAdvSystem compiled scripts", ".srp"),
    NativeEngineDefinition("tmrhiro-text", "TmrHiroAdvSystem text scripts", ".txt", ambiguous=True),
    NativeEngineDefinition("whale", "Whale", ".txt", ambiguous=True),
    NativeEngineDefinition("yuris", "YU-RIS", ".ybn", "yst_list.ybn"),
)

_DEFINITIONS = {item.engine_id: item for item in ENGINE_DEFINITIONS}

_EXTENSION_ENGINE_IDS = {}
_EXACT_NAME_ENGINE_IDS = {}
for _definition in ENGINE_DEFINITIONS:
    if _definition.exact_file_name:
        _EXACT_NAME_ENGINE_IDS[_definition.exact_file_name.casefold()] = _definition.engine_id
    else:
        _EXTENSION_ENGINE_IDS.setdefault(_definition.extension.casefold(), set()).add(_definition.engine_id)
_SKIP_DIRS = {
    ".git", ".svn", "__pycache__", "node_modules", "www", "bg", "background",
    "backgrounds", "bgm", "cg", "char", "character", "characters", "cache",
    "effect", "effects", "font", "fonts", "image", "images", "movie", "movies",
    "music", "se", "sound", "sounds", "voice", "voices", "video", "videos",
    "savedata", "save", "screenshots", "thumbnails",
}
_TEXT_HINT_DIRS = {"data", "script", "scripts", "scenario", "scenarios", "message", "messages"}


class AmbiguousEngineError(ValueError):
    def __init__(self, candidates: list[NativeEngineDefinition]):
        self.candidates = candidates
        super().__init__(
            "A script extension is shared or generic in this game folder. Choose the parser that matches the game: "
            + ", ".join(item.display_name for item in candidates)
        )


def _iter_game_files(root: Path):
    for current, directories, filenames in os.walk(root, followlinks=False):
        directories[:] = [
            name for name in directories
            if name.casefold() not in _SKIP_DIRS
            and not (Path(current) / name).is_symlink()
        ]
        for filename in filenames:
            path = Path(current) / filename
            try:
                if path.is_symlink() or not path.is_file():
                    continue
            except OSError:
                continue
            yield path


def find_native_engine_candidates(folder: Path) -> list[NativeEngineDefinition]:
    root = folder.expanduser().resolve()
    if not root.is_dir():
        return []

    found: set[str] = set()
    txt_found = False
    map_found = False
    mes_found = False
    xp3_found = False
    for path in _iter_game_files(root):
        suffix = path.suffix.casefold()
        leaf = path.name.casefold()
        relative_parts = {part.casefold() for part in path.relative_to(root).parts[:-1]}
        if suffix == ".xp3" and (path.parent == root or path.parent.name.casefold() == "data"):
            xp3_found = True
        exact_engine = _EXACT_NAME_ENGINE_IDS.get(leaf)
        if exact_engine:
            found.add(exact_engine)
        if suffix == ".txt":
            if relative_parts & _TEXT_HINT_DIRS or any(token in leaf for token in ("scenario", "script", "message", "text")):
                txt_found = True
        else:
            found.update(_EXTENSION_ENGINE_IDS.get(suffix, ()))

        if suffix == ".map":
            map_found = True
        elif suffix == ".mes":
            mes_found = True

    if txt_found:
        found.update(("reallive", "tmrhiro-text", "whale", "kirikiri-ks-text", "artemis-text-txt"))

    if xp3_found:
        found.discard("kirikiri-ks")

    if map_found and mes_found:
        found.update(("silkys-map", "silkys-mes"))
    elif map_found:
        found.add("silkys-map")
    elif mes_found:
        found.add("silkys-mes")

    if (root / "yst_list.ybn").is_file():
        found.add("yuris")

    return [item for item in ENGINE_DEFINITIONS if item.engine_id in found]


def get_native_engine(folder: Path, engine_id: str) -> "NativeEngineAdapter":
    if engine_id == "kirikiri-ks-text":
        definition = NativeEngineDefinition(
            "kirikiri-ks-text", "KiriKiri KAG text scripts", ".txt", ambiguous=True
        )
    elif engine_id == "artemis-text-txt":
        definition = NativeEngineDefinition(
            "artemis-text-txt", "Artemis text scripts (.txt)", ".txt", ambiguous=True
        )
    else:
        try:
            definition = _DEFINITIONS[engine_id]
        except KeyError as exc:
            raise ValueError(f"Unknown built-in engine: {engine_id}") from exc
    return NativeEngineAdapter(folder, definition)


def _host_executable() -> Path:
    candidates: list[Path] = []
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        candidates.append(Path(bundled) / "native" / "KotoBridge.EngineHost.exe")
    candidates.append(Path(sys.executable).resolve().parent / "native" / "KotoBridge.EngineHost.exe")
    repository_root = Path(__file__).resolve().parents[3]
    candidates.extend((
        repository_root / "build" / "native" / "KotoBridge.EngineHost.exe",
        repository_root / "native" / "KotoBridge.EngineHost" / "bin" / "Release" / "net10.0" / "win-x64" / "publish" / "KotoBridge.EngineHost.exe",
        repository_root / "native" / "KotoBridge.EngineHost" / "bin" / "Release" / "net10.0" / "KotoBridge.EngineHost.exe",
    ))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError(
        "KotoBridge's built-in engine runtime is missing. Reinstall the complete KotoBridge package; "
        "no separate engine tool is required or supported."
    )


def _run_host(args: list[str], timeout: int = 1800) -> dict[str, Any]:
    executable = _host_executable()
    try:
        result = subprocess.run(
            [str(executable), *args],
            cwd=str(executable.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("The built-in engine parser timed out. The original game files were not changed.") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not start KotoBridge's built-in engine runtime: {exc}") from exc

    payload = None
    for line in reversed(result.stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            candidate = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and "success" in candidate:
            payload = candidate
            break

    if payload is None:
        diagnostic = (result.stderr or result.stdout or "The engine runtime returned no diagnostic output.").strip()
        raise RuntimeError(f"The built-in engine runtime returned an invalid response.\n\n{diagnostic[-5000:]}")
    if result.returncode != 0 or not payload.get("success"):
        detail = payload.get("error") or result.stderr or "The engine parser did not complete."
        raise RuntimeError(str(detail))
    return payload


class NativeEngineAdapter(EngineAdapter):
    engine_id = "native-engine"
    display_name = "Built-in visual novel engine"

    def __init__(self, root: Path, definition: NativeEngineDefinition):
        self.root = root.expanduser().resolve()
        self.definition = definition
        self.engine_id = definition.engine_id
        self.display_name = definition.display_name

    @classmethod
    def detect(cls, root: Path) -> bool:
        return bool(find_native_engine_candidates(root))

    def _extract_to(self, root: Path, scripts_dir: Path) -> dict[str, Any]:
        if scripts_dir.exists() and any(scripts_dir.iterdir()):
            raise FileExistsError(f"Extraction workspace is not empty: {scripts_dir}")
        scripts_dir.mkdir(parents=True, exist_ok=True)
        report = _run_host(["extract", str(root), str(scripts_dir), self.engine_id])
        if not report.get("files"):
            raise RuntimeError("The selected engine did not produce any editable script rows.")
        return report

    @staticmethod
    def _source_file_from_jsonl(jsonl_name: str, extension: str) -> str:
        path = PurePosixPath(jsonl_name)
        if extension:
            return path.with_suffix(extension).as_posix()
        return path.with_suffix("").as_posix()

    def extract(self, root: Path) -> list[TranslationEntry]:
        if root.expanduser().resolve() != self.root:
            self.root = root.expanduser().resolve()
        with tempfile.TemporaryDirectory(prefix="kotobridge-engine-extract-") as temp_name:
            scripts_dir = Path(temp_name) / "strings"
            report = self._extract_to(self.root, scripts_dir)
            entries: list[TranslationEntry] = []
            for raw_rel in report["files"]:
                rel = PurePosixPath(raw_rel).as_posix()
                jsonl_path = scripts_dir.joinpath(*PurePosixPath(rel).parts)
                source_extension = "" if self.engine_id == "tmrhiro-text" else self.definition.extension
                source_file = self._source_file_from_jsonl(rel, source_extension)
                try:
                    lines = jsonl_path.read_text(encoding="utf-8-sig").splitlines()
                except (OSError, UnicodeDecodeError) as exc:
                    raise RuntimeError(f"Could not read extracted script rows for {source_file}: {exc}") from exc

                for row_index, line in enumerate(lines):
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise RuntimeError(f"Invalid engine extraction row in {rel}:{row_index + 1}") from exc
                    if not isinstance(row, dict):
                        continue

                    speaker_names: list[str] = []
                    name = row.get("name")
                    names = row.get("names")
                    if isinstance(name, str) and name.strip():
                        speaker_names.append(name)
                        entries.append(TranslationEntry.build(
                            name, source_file,
                            ["native-jsonl", rel, row_index, "name"],
                            "Character name",
                        ))
                    elif isinstance(names, list):
                        for name_index, item in enumerate(names):
                            if isinstance(item, str) and item.strip():
                                speaker_names.append(item)
                                entries.append(TranslationEntry.build(
                                    item, source_file,
                                    ["native-jsonl", rel, row_index, "names", name_index],
                                    "Character name",
                                ))

                    caption = row.get("caption")
                    if isinstance(caption, str) and caption.strip():
                        entries.append(TranslationEntry.build(
                            caption, source_file,
                            ["native-jsonl", rel, row_index, "caption"],
                            "Game configuration caption",
                        ))

                    message = row.get("message")
                    if isinstance(message, str) and message.strip():
                        context = "Dialogue"
                        if speaker_names:
                            context += " · Speaker: " + " / ".join(speaker_names)
                        entries.append(TranslationEntry.build(
                            message, source_file,
                            ["native-jsonl", rel, row_index, "message"],
                            context,
                        ))

            if not entries:
                errors = report.get("errors") or []
                details = "\n".join(str(item) for item in errors[:12])
                raise RuntimeError("The built-in engine parser found no editable dialogue or character names." + ("\n\n" + details if details else ""))
            return entries

    def _build_patched_output(
        self, root: Path, output: Path, entries: list[TranslationEntry]
    ) -> list[str]:
        if output.exists() and any(output.iterdir()):
            raise FileExistsError(f"Patch staging folder must be empty: {output}")
        output.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix="kotobridge-engine-patch-") as temp_name:
            scripts_dir = Path(temp_name) / "strings"
            report = self._extract_to(root, scripts_dir)
            grouped: dict[str, list[TranslationEntry]] = {}
            for entry in entries:
                locator = entry.locator or []
                if len(locator) < 4 or locator[0] != "native-jsonl" or not entry.target.strip():
                    continue
                grouped.setdefault(str(locator[1]), []).append(entry)

            changed_rows = 0
            for rel, file_entries in grouped.items():
                jsonl_path = scripts_dir.joinpath(*PurePosixPath(rel).parts)
                lines = jsonl_path.read_text(encoding="utf-8-sig").splitlines()
                rows = [json.loads(line) for line in lines if line.strip()]
                for entry in file_entries:
                    locator = entry.locator or []
                    row_index = int(locator[2])
                    field = str(locator[3])
                    if row_index < 0 or row_index >= len(rows):
                        raise ValueError(f"The source changed since extraction: {entry.file}.")
                    row = rows[row_index]
                    validate_protected_tokens(entry.source, entry.target)
                    if field == "names":
                        name_index = int(locator[4])
                        values = row.get("names")
                        if not isinstance(values, list) or name_index < 0 or name_index >= len(values):
                            raise ValueError(f"The character-name source changed since extraction: {entry.file}.")
                        current = values[name_index]
                        if current != entry.source:
                            raise ValueError(f"The source text changed since extraction: {entry.file}.")
                        values[name_index] = entry.target
                    else:
                        current = row.get(field)
                        if current != entry.source:
                            raise ValueError(f"The source text changed since extraction: {entry.file}.")
                        row[field] = entry.target
                    changed_rows += 1

                jsonl_path.write_text(
                    "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows),
                    encoding="utf-8",
                )

            if changed_rows == 0:
                raise ValueError("There are no translated entries for this built-in engine.")

            source_extension = "" if self.engine_id == "tmrhiro-text" else self.definition.extension
            manifest_items = []
            for rel in grouped:
                relative = PurePosixPath(rel)
                if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
                    raise ValueError(f"Unsafe extracted script path: {rel}")
                jsonl_file = (scripts_dir / Path(*relative.parts)).resolve()
                try:
                    jsonl_file.relative_to(scripts_dir.resolve())
                except ValueError as exc:
                    raise ValueError(f"Extracted script path escaped its workspace: {rel}") from exc
                source_name = self._source_file_from_jsonl(rel, source_extension)
                manifest_items.append({"input_script": source_name, "text_script": rel})

            manifest_path = Path(temp_name) / "insert-manifest.json"
            manifest_path.write_text(
                json.dumps(manifest_items, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            insert_report = _run_host([
                "insert", str(root), str(scripts_dir), str(output),
                self.engine_id, str(manifest_path),
            ])
            reported_files = insert_report.get("files") or []
            staged_files = self._list_staged_files(output)
            if reported_files:
                reported_set = {PurePosixPath(str(name)).as_posix() for name in reported_files}
                staged_files = [name for name in staged_files if name in reported_set]
            return staged_files

    @staticmethod
    def _list_staged_files(output: Path) -> list[str]:
        files: list[str] = []
        for path in output.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(output).as_posix()
            if relative.casefold() == "yst_list.ybn":
                continue
            files.append(relative)
        if not files:
            raise RuntimeError("The engine reinserter did not produce any patchable files.")
        return sorted(files)

    def export(self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str) -> None:
        source = root.expanduser().resolve()
        destination = output.expanduser().resolve()
        if destination == source or source in destination.parents or destination in source.parents:
            raise ValueError("Choose a translated-copy folder separate from the original game folder.")
        if destination.exists():
            raise FileExistsError(f"Output folder already exists: {destination}")
        with tempfile.TemporaryDirectory(prefix="kotobridge-engine-copy-") as temp_name:
            staging = Path(temp_name) / "patched"
            names = self._build_patched_output(source, staging, entries)
            shutil.copytree(source, destination)
            for relative in names:
                src = staging.joinpath(*PurePosixPath(relative).parts)
                dst = destination.joinpath(*PurePosixPath(relative).parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

    def export_patch_files(
        self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str
    ) -> list[str]:
        return self._build_patched_output(root.expanduser().resolve(), output.expanduser().resolve(), entries)
