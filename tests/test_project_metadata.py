from __future__ import annotations

import json
from pathlib import Path

from kotobridge.models import TranslationEntry
from kotobridge.project import Project


def test_project_name_and_language_preferences_round_trip(tmp_path: Path):
    game_root = tmp_path / "Kaminoyu"
    game_root.mkdir()
    entry = TranslationEntry.build(
        "こんにちは",
        "scenario/start.ks",
        ["kag-line", 0],
        "Dialogue",
    )
    project = Project(
        game_root,
        "kirikiri-kag-loose",
        "KiriKiri / KAG",
        [entry],
        project_name="Kami no Yu English",
        source_language="JA",
        target_language="EN-US",
    )
    path = tmp_path / "Kami no Yu English.kotobridge.json"

    project.save(path)
    loaded = Project.load(path)

    assert loaded.project_name == "Kami no Yu English"
    assert loaded.source_language == "JA"
    assert loaded.target_language == "EN-US"
    assert loaded.engine_id == project.engine_id
    assert len(loaded.entries) == 1
    assert loaded.entries[0].source == "こんにちは"


def test_project_load_defaults_metadata_for_older_schema_one_files(tmp_path: Path):
    game_root = tmp_path / "Game"
    game_root.mkdir()
    entry = TranslationEntry.build(
        "さようなら",
        "scenario/start.ks",
        ["kag-line", 2],
        "Dialogue",
    )
    project = Project(game_root, "legacy", "Legacy engine", [entry])
    path = tmp_path / "legacy.kotobridge.json"
    project.save(path)

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.pop("project_name")
    payload.pop("source_language")
    payload.pop("target_language")
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    loaded = Project.load(path)

    assert loaded.project_name == "Game"
    assert loaded.source_language == "JA"
    assert loaded.target_language == "EN-US"
