import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from kotobridge.patch_installer import apply_game_patch_zip


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_patch(path: Path, files: list[tuple[str, bytes, bytes | None]]):
    rows = []
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for relative, patched, original in files:
            archive.writestr(relative, patched)
            rows.append({
                "path": relative,
                "sha256": sha(patched),
                "original_sha256": sha(original) if original is not None else None,
            })
        manifest = {
            "format": "KotoBridge Game Patch",
            "schema_version": 1,
            "engine_id": "test",
            "engine_name": "Test engine",
            "target_language": "EN-US",
            "file_count": len(rows),
            "files": rows,
        }
        archive.writestr(
            "_KotoBridge_Patch_Info/manifest.json",
            json.dumps(manifest).encode("utf-8"),
        )
        archive.writestr("_KotoBridge_Patch_Info/INSTALL.txt", "test patch")


def test_apply_patch_validates_and_backs_up_original_files(tmp_path: Path):
    game = tmp_path / "Game"
    (game / "data").mkdir(parents=True)
    original = b"Japanese script"
    (game / "data" / "scene.ks").write_bytes(original)
    patch = tmp_path / "english.zip"
    make_patch(patch, [("data/scene.ks", b"English script", original)])

    result = apply_game_patch_zip(patch, game)

    assert result.files_applied == 1
    assert (game / "data" / "scene.ks").read_bytes() == b"English script"
    assert (result.backup_folder / "data" / "scene.ks").read_bytes() == original
    backup_manifest = json.loads((result.backup_folder / "backup_manifest.json").read_text(encoding="utf-8"))
    assert backup_manifest["files"] == [{"path": "data/scene.ks", "existed": True}]


def test_apply_patch_rejects_wrong_game_version_before_writing(tmp_path: Path):
    game = tmp_path / "Game"
    game.mkdir()
    (game / "scene.ks").write_bytes(b"different original")
    patch = tmp_path / "english.zip"
    make_patch(patch, [("scene.ks", b"translated", b"expected original")])

    with pytest.raises(ValueError, match="does not match.*expected original"):
        apply_game_patch_zip(patch, game)

    assert (game / "scene.ks").read_bytes() == b"different original"
    assert not list(tmp_path.glob("Game_KotoBridge_Backup_*"))


def test_apply_patch_rejects_path_traversal(tmp_path: Path):
    game = tmp_path / "Game"
    game.mkdir()
    patch = tmp_path / "malicious.zip"
    make_patch(patch, [("../outside.txt", b"bad", None)])

    with pytest.raises(ValueError, match="Unsafe patch path"):
        apply_game_patch_zip(patch, game)

    assert not (tmp_path / "outside.txt").exists()


def test_apply_patch_refuses_executable_payload(tmp_path: Path):
    game = tmp_path / "Game"
    game.mkdir()
    patch = tmp_path / "malicious.zip"
    make_patch(patch, [("launcher.exe", b"not a real executable", None)])

    with pytest.raises(ValueError, match="blocked executable"):
        apply_game_patch_zip(patch, game)
    assert not (game / "launcher.exe").exists()


def test_apply_patch_can_install_a_new_script_file(tmp_path: Path):
    game = tmp_path / "Game"
    game.mkdir()
    patch = tmp_path / "english.zip"
    make_patch(patch, [("game/tl/english.rpy", b"translate english strings:", None)])

    result = apply_game_patch_zip(patch, game)

    assert result.files_applied == 1
    assert (game / "game" / "tl" / "english.rpy").read_bytes() == b"translate english strings:"
    assert not (result.backup_folder / "game" / "tl" / "english.rpy").exists()


def test_apply_patch_rejects_symlinked_target_directory(tmp_path: Path):
    game = tmp_path / "Game"
    outside = tmp_path / "Outside"
    game.mkdir()
    outside.mkdir()
    (outside / "scene.ks").write_bytes(b"original")
    (game / "scenario").symlink_to(outside, target_is_directory=True)
    patch = tmp_path / "english.zip"
    make_patch(patch, [("scenario/scene.ks", b"translated", b"original")])

    with pytest.raises(ValueError, match="symbolic-link directory"):
        apply_game_patch_zip(patch, game)

    assert (outside / "scene.ks").read_bytes() == b"original"


def test_apply_patch_rejects_patch_archive_inside_game_folder(tmp_path: Path):
    game = tmp_path / "Game"
    game.mkdir()
    patch = game / "english.zip"
    make_patch(patch, [("scene.ks", b"translated", None)])

    with pytest.raises(ValueError, match="outside the game folder"):
        apply_game_patch_zip(patch, game)
