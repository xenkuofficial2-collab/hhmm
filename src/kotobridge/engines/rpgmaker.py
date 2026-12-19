from __future__ import annotations

import json
import shutil
from pathlib import Path, PureWindowsPath
from typing import Any

from kotobridge.engines.base import EngineAdapter
from kotobridge.models import TranslationEntry
from kotobridge.placeholders import validate_protected_tokens


DATABASE_FIELDS: dict[str, tuple[str, ...]] = {
    "Actors.json": ("name", "nickname", "profile"),
    "Classes.json": ("name",),
    "Skills.json": ("name", "description"),
    "Items.json": ("name", "description"),
    "Weapons.json": ("name", "description"),
    "Armors.json": ("name", "description"),
    "Enemies.json": ("name",),
    "States.json": ("name", "message1", "message2", "message3", "message4"),
    "Troops.json": ("name",),
}


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _get_at_path(node: Any, locator: list[Any]) -> Any:
    for part in locator:
        node = node[part]
    return node


def _set_at_path(node: Any, locator: list[Any], value: Any) -> None:
    if not locator:
        raise ValueError("Empty JSON locator")
    parent = _get_at_path(node, locator[:-1])
    parent[locator[-1]] = value


class RpgMakerAdapter(EngineAdapter):
    engine_id = "rpgmaker-mv-mz"
    display_name = "RPG Maker MV / MZ"

    @classmethod
    def _data_dir(cls, root: Path) -> Path | None:
        for candidate in (root / "www" / "data", root / "data"):
            if (candidate / "System.json").is_file():
                return candidate
        return None

    @classmethod
    def detect(cls, root: Path) -> bool:
        return cls._data_dir(root) is not None

    def extract(self, root: Path) -> list[TranslationEntry]:
        data_dir = self._data_dir(root)
        if data_dir is None:
            raise ValueError("Could not find data/System.json or www/data/System.json")

        entries: list[TranslationEntry] = []
        for path in sorted(data_dir.glob("*.json")):
            rel = path.relative_to(root).as_posix()
            try:
                data = _read_json(path)
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(f"Could not read {rel}: {exc}") from exc

            if path.name == "System.json":
                self._extract_system(data, rel, entries)
            elif path.name in DATABASE_FIELDS and isinstance(data, list):
                for index, record in enumerate(data):
                    if not isinstance(record, dict):
                        continue
                    for field in DATABASE_FIELDS[path.name]:
                        value = record.get(field)
                        if isinstance(value, str) and value.strip():
                            entries.append(TranslationEntry.build(
                                value, rel, [index, field], f"{path.stem} · {field}"
                            ))
            if path.name.startswith("Map") or path.name == "CommonEvents.json":
                self._extract_event_commands(data, rel, entries)

        # De-duplicate by stable entry id while preserving discovery order.
        return list({entry.entry_id: entry for entry in entries}.values())

    @staticmethod
    def _extract_system(data: Any, rel: str, entries: list[TranslationEntry]) -> None:
        if not isinstance(data, dict):
            return
        title = data.get("gameTitle")
        if isinstance(title, str) and title.strip():
            entries.append(TranslationEntry.build(title, rel, ["gameTitle"], "Game title"))
        currency = data.get("currencyUnit")
        if isinstance(currency, str) and currency.strip():
            entries.append(TranslationEntry.build(currency, rel, ["currencyUnit"], "Currency unit"))
        terms = data.get("terms")
        if isinstance(terms, dict):
            def walk(node: Any, locator: list[Any], label: str) -> None:
                if isinstance(node, str) and node.strip():
                    entries.append(TranslationEntry.build(node, rel, locator, f"System terms · {label}"))
                elif isinstance(node, list):
                    for idx, item in enumerate(node):
                        walk(item, locator + [idx], label)
                elif isinstance(node, dict):
                    for key, item in node.items():
                        walk(item, locator + [key], f"{label}/{key}")
            walk(terms, ["terms"], "terms")

    @staticmethod
    def _extract_event_commands(data: Any, rel: str, entries: list[TranslationEntry]) -> None:
        def walk(node: Any, locator: list[Any]) -> None:
            if isinstance(node, dict):
                code = node.get("code")
                params = node.get("parameters")
                if isinstance(params, list):
                    if code in (401, 405) and params and isinstance(params[0], str) and params[0].strip():
                        entries.append(TranslationEntry.build(
                            params[0], rel, locator + ["parameters", 0], f"Event dialogue · code {code}"
                        ))
                    elif code == 102 and params and isinstance(params[0], list):
                        for idx, choice in enumerate(params[0]):
                            if isinstance(choice, str) and choice.strip():
                                entries.append(TranslationEntry.build(
                                    choice, rel, locator + ["parameters", 0, idx], "Event choice"
                                ))
                    elif code in (320, 324, 325) and params and isinstance(params[0], str) and params[0].strip():
                        context = {320: "Actor name", 324: "Actor nickname", 325: "Actor profile"}[code]
                        entries.append(TranslationEntry.build(
                            params[0], rel, locator + ["parameters", 0], context
                        ))
                for key, value in node.items():
                    walk(value, locator + [key])
            elif isinstance(node, list):
                for idx, value in enumerate(node):
                    walk(value, locator + [idx])
        walk(data, [])

    def _build_updated_files(self, root: Path, entries: list[TranslationEntry]) -> dict[str, Any]:
        changed: dict[str, Any] = {}
        for entry in entries:
            if not entry.target.strip() or not entry.locator:
                continue
            rel_path = Path(entry.file)
            windows_path = PureWindowsPath(entry.file)
            if (
                rel_path.is_absolute() or windows_path.is_absolute() or windows_path.drive
                or ".." in rel_path.parts or ".." in windows_path.parts
                or "\\" in entry.file
            ):
                raise ValueError(f"Unsafe RPG Maker source path: {entry.file}.")
            source_file = root
            for component in rel_path.parts:
                source_file = source_file / component
                if source_file.is_symlink():
                    raise ValueError(f"RPG Maker source path contains a symbolic link: {entry.file}.")
            if not source_file.is_file():
                raise ValueError(f"RPG Maker source file disappeared: {entry.file}.")
            rel_name = rel_path.as_posix()
            if rel_name not in changed:
                changed[rel_name] = _read_json(source_file)
            current_value = _get_at_path(changed[rel_name], entry.locator)
            if current_value != entry.source:
                raise ValueError(f"RPG Maker source text changed since extraction: {entry.file}.")
            validate_protected_tokens(entry.source, entry.target)
            _set_at_path(changed[rel_name], entry.locator, entry.target)
        return changed

    @staticmethod
    def _write_updated_files(output: Path, changed: dict[str, Any]) -> list[str]:
        written: list[str] = []
        for rel_name, data in changed.items():
            path = output / Path(rel_name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            written.append(rel_name)
        return written

    def export(self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str) -> None:
        source = root.resolve()
        destination = output.resolve()
        if destination == source or source in destination.parents or destination in source.parents:
            raise ValueError("Choose an output folder separate from (and not above) the original game folder.")
        if destination.exists():
            raise FileExistsError(f"Output folder already exists: {destination}")

        shutil.copytree(source, destination)
        changed = self._build_updated_files(source, entries)
        self._write_updated_files(destination, changed)

    def export_patch_files(
        self, root: Path, output: Path, entries: list[TranslationEntry], target_language: str
    ) -> list[str]:
        source = root.resolve()
        destination = output.resolve()
        if destination == source or source in destination.parents:
            raise ValueError("Choose a patch staging folder outside the original game folder.")
        if destination.exists():
            raise FileExistsError(f"Patch staging folder already exists: {destination}")
        destination.mkdir(parents=True)
        changed = self._build_updated_files(source, entries)
        written = self._write_updated_files(destination, changed)
        if not written:
            raise ValueError("There are no translated RPG Maker entries to export.")
        return written
