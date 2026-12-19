from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from kotobridge.models import TranslationEntry

SOURCE_KEYS = ("source", "original", "text", "msgid")
TARGET_KEYS = ("target", "translation", "translated", "msgstr")


def _pick_key(record: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    return next((key for key in keys if key in record), None)


def scan_strings_file(path: Path) -> tuple[str, list[TranslationEntry]]:
    path = path.expanduser().resolve()
    if not path.is_file():
        raise ValueError("Choose an existing CSV or JSON file.")
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise ValueError("The CSV file has no header row.")
            rows = list(reader)
            source_key = _pick_key({key: None for key in reader.fieldnames}, SOURCE_KEYS)
            if source_key is None:
                raise ValueError("CSV needs a source/original/text column.")
            target_key = _pick_key({key: None for key in reader.fieldnames}, TARGET_KEYS) or "translation"
        entries = []
        for index, row in enumerate(rows):
            source = row.get(source_key, "") or ""
            if not source.strip():
                continue
            target = row.get(target_key, "") or ""
            entries.append(TranslationEntry.build(
                source, path.name, [index, source_key, target_key],
                row.get("context", "") or row.get("comment", "") or "CSV row", target,
            ))
        return "file-csv", entries

    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        rows = data
        list_locator: list[Any] = []
        if isinstance(data, dict) and isinstance(data.get("strings"), list):
            rows = data["strings"]
            list_locator = ["strings"]
        entries: list[TranslationEntry] = []
        if isinstance(rows, list):
            for index, row in enumerate(rows):
                if isinstance(row, str) and row.strip():
                    entries.append(TranslationEntry.build(row, path.name, list_locator + [index], f"JSON item {index + 1}"))
                    continue
                if not isinstance(row, dict):
                    continue
                source_key = _pick_key(row, SOURCE_KEYS)
                if source_key is None or not isinstance(row.get(source_key), str) or not row[source_key].strip():
                    continue
                target_key = _pick_key(row, TARGET_KEYS) or "translation"
                target = row.get(target_key, "")
                if not isinstance(target, str):
                    target = ""
                context = row.get("context") or row.get("comment") or row.get("id") or f"JSON item {index + 1}"
                entries.append(TranslationEntry.build(
                    row[source_key], path.name, list_locator + [index, source_key, target_key], str(context), target
                ))
        elif isinstance(data, dict):
            for key, value in data.items():
                if key == "strings" or not isinstance(value, str) or not value.strip():
                    continue
                entries.append(TranslationEntry.build(value, path.name, [key], f"JSON key · {key}"))
        if not entries:
            raise ValueError("No strings found. JSON must be a list of strings/records, a {strings: [...]} object, or a key-to-text map.")
        return "file-json", entries

    raise ValueError("Supported import types in this build: .csv and .json")


def export_strings_file(source_file: Path, output_dir: Path, entries: list[TranslationEntry], file_format: str) -> Path:
    source_file = source_file.resolve()
    output_dir = output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"Output folder already exists: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    destination = output_dir / source_file.name

    if file_format == "file-csv":
        with source_file.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            fieldnames = list(reader.fieldnames or [])
            rows = list(reader)
        for entry in entries:
            if not entry.target.strip() or not entry.locator:
                continue
            index, _source_key, target_key = entry.locator
            while target_key not in fieldnames:
                fieldnames.append(target_key)
            if int(index) < len(rows):
                rows[int(index)][target_key] = entry.target
        with destination.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        return destination

    if file_format == "file-json":
        data = json.loads(source_file.read_text(encoding="utf-8-sig"))
        for entry in entries:
            if not entry.target.strip() or not entry.locator:
                continue
            locator = entry.locator
            if len(locator) >= 3 and isinstance(locator[-2], str) and isinstance(locator[-1], str):
                record: Any = data
                for part in locator[:-2]:
                    record = record[part]
                if isinstance(record, dict):
                    record[locator[-1]] = entry.target
                continue
            node: Any = data
            for part in locator[:-1]:
                node = node[part]
            last = locator[-1]
            if isinstance(node, dict) and last in node:
                node[last] = entry.target
            elif isinstance(node, list) and isinstance(last, int) and last < len(node):
                if isinstance(node[last], str):
                    node[last] = entry.target
        destination.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return destination

    raise ValueError(f"Unknown imported file type: {file_format}")
