import json
import zipfile
from pathlib import Path

import pytest

from kotobridge.models import TranslationEntry
from kotobridge.project import Project


def make_project(folder: Path, text: str = "こんにちは") -> Project:
    entry = TranslationEntry.build(text, "scenario/start.ks", ["kag-line", 0], "KAG dialogue")
    return Project(folder, "kirikiri-kag-loose", "Kirikiri / KAG", [entry])


def test_translation_patch_contains_only_manifest_and_applies(tmp_path: Path):
    source = make_project(tmp_path / "original")
    source.entries[0].target = "Hello"
    patch = tmp_path / "hello.kbpatch"
    source.export_patch(patch, "EN-US")

    with zipfile.ZipFile(patch) as archive:
        assert archive.namelist() == ["manifest.json"]
        payload = json.loads(archive.read("manifest.json"))
        assert payload["entry_count"] == 1
        assert payload["entries"][0]["source"] == "こんにちは"
        assert payload["entries"][0]["target"] == "Hello"

    target = make_project(tmp_path / "recipient")
    assert target.apply_patch(patch) == (1, 0)
    assert target.entries[0].target == "Hello"


def test_patch_refuses_other_game_engine(tmp_path: Path):
    source = make_project(tmp_path / "original")
    source.entries[0].target = "Hello"
    patch = tmp_path / "hello.kbpatch"
    source.export_patch(patch)
    other = Project(tmp_path / "other", "renpy", "Ren'Py", [])
    with pytest.raises(ValueError, match="patch is for"):
        other.apply_patch(patch)


def test_patch_refuses_no_matching_source_version(tmp_path: Path):
    source = make_project(tmp_path / "original")
    source.entries[0].target = "Hello"
    patch = tmp_path / "hello.kbpatch"
    source.export_patch(patch)
    changed = make_project(tmp_path / "recipient", "こんにちは！")
    with pytest.raises(ValueError, match="None of this patch's lines match"):
        changed.apply_patch(patch)
