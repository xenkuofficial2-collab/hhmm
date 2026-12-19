import json
import zipfile
from pathlib import Path

import pytest

from kotobridge.models import TranslationEntry
from kotobridge.project import Project


class FakePatchAdapter:
    engine_id = "test-engine"

    def export_patch_files(self, root, output, entries, target_language):
        output.mkdir(parents=True)
        (output / "data").mkdir()
        (output / "data" / "scenario.ks").write_text("Hello", encoding="utf-8")
        # A simulated faulty backend attempts to include an executable; the
        # package writer must still block it.
        (output / "game.exe").write_bytes(b"changed executable")
        return ["data/scenario.ks", "game.exe"]


def test_export_game_patch_contains_only_changed_non_executable_files(tmp_path: Path, monkeypatch):
    game = tmp_path / "Original VN"
    (game / "data").mkdir(parents=True)
    (game / "data" / "scenario.ks").write_text("こんにちは", encoding="utf-8")
    (game / "game.exe").write_bytes(b"original executable")
    (game / "audio.ogg").write_bytes(b"unchanged audio")
    (game / "background.png").write_bytes(b"unchanged image")

    entry = TranslationEntry.build("こんにちは", "data/scenario.ks", ["kag-line", 0], "Dialogue", "Hello")
    project = Project(game, "test-engine", "Test VN engine", [entry])
    monkeypatch.setattr("kotobridge.project.detect_engine", lambda _root, _engine_id=None: FakePatchAdapter())

    archive_path = tmp_path / "english-patch.zip"
    returned_path, count = project.export_game_patch(archive_path, "EN-US")

    assert returned_path == archive_path
    assert count == 1
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        assert "data/scenario.ks" in names
        assert "game.exe" not in names
        assert "audio.ogg" not in names
        assert "background.png" not in names
        manifest = json.loads(archive.read("_KotoBridge_Patch_Info/manifest.json"))
        assert manifest["file_count"] == 1
        assert manifest["files"][0]["path"] == "data/scenario.ks"
        assert archive.read("data/scenario.ks") == b"Hello"


def test_export_game_patch_can_be_applied_with_backup(tmp_path: Path, monkeypatch):
    from kotobridge.patch_installer import apply_game_patch_zip

    game = tmp_path / "Original VN"
    (game / "data").mkdir(parents=True)
    original = "こんにちは".encode("utf-8")
    (game / "data" / "scenario.ks").write_bytes(original)
    project = Project(
        game,
        "test-engine",
        "Test VN engine",
        [TranslationEntry.build("こんにちは", "data/scenario.ks", ["kag-line", 0], "Dialogue", "Hello")],
    )
    monkeypatch.setattr("kotobridge.project.detect_engine", lambda _root, _engine_id=None: FakePatchAdapter())
    patch = tmp_path / "english-patch.zip"
    project.export_game_patch(patch, "EN-US")

    result = apply_game_patch_zip(patch, game)

    assert result.files_applied == 1
    assert (game / "data" / "scenario.ks").read_text(encoding="utf-8") == "Hello"
    assert (result.backup_folder / "data" / "scenario.ks").read_bytes() == original


def test_export_game_patch_rejects_standalone_csv_json_project(tmp_path: Path):
    source = tmp_path / "strings.csv"
    source.write_text("source,translation\nこんにちは,Hello\n", encoding="utf-8")
    from kotobridge.file_formats import scan_strings_file
    file_format, entries = scan_strings_file(source)
    project = Project(source.parent, file_format, "CSV strings file", entries, source)
    with pytest.raises(ValueError, match="requires a detected game folder"):
        project.export_game_patch(tmp_path / "patch.zip")


def test_export_game_patch_rejects_archive_path_inside_game_folder(tmp_path: Path, monkeypatch):
    game = tmp_path / "Original VN"
    game.mkdir()
    project = Project(game, "test-engine", "Test engine", [
        TranslationEntry.build("Japanese", "scene.ks", [0], "Dialogue", "English")
    ])
    monkeypatch.setattr("kotobridge.project.detect_engine", lambda _root, _engine_id=None: FakePatchAdapter())
    with pytest.raises(ValueError, match="outside the original game folder"):
        project.export_game_patch(game / "english.zip")
