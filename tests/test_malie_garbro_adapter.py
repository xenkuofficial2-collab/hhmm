from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from kotobridge.engines.malie import MalieAdapter
from kotobridge.models import TranslationEntry
from kotobridge.project import Project


def _inspection(root: Path):
    return SimpleNamespace(
        root=str(root),
        engine="Malie System",
        confidence="very-high",
        executable=str(root / "malie.exe"),
        has_data_directory=True,
        data_archives=["data/packed.bin"],
        resource_candidates=["data/packed.bin"],
        loose_exec_files=[],
        malie_support_files=[],
        notes=[],
    )


def test_create_project_uses_garbro_for_malie_archive_exec(tmp_path: Path, monkeypatch):
    root = tmp_path / "MalieGame"
    (root / "data").mkdir(parents=True)
    (root / "malie.exe").write_bytes(b"synthetic executable fixture")
    (root / "data" / "packed.bin").write_bytes(b"archive fixture")
    exec_bytes = b"validated synthetic Malie EXEC"

    monkeypatch.setattr(
        "kotobridge.engines.malie.inspect_malie_game_folder",
        _inspection,
    )
    monkeypatch.setattr(
        MalieAdapter,
        "_archives_with_exec",
        staticmethod(lambda *_args, **_kwargs: []),
    )
    monkeypatch.setattr(
        MalieAdapter,
        "_probe_raw_exec_candidates",
        staticmethod(lambda *_args, **_kwargs: ([], [])),
    )

    def inspect_archive(path: Path):
        assert path == root / "data" / "packed.bin"
        return {
            "success": True,
            "format": {"tag": "SyntheticArchive", "can_write": False},
            "entry_count": 1,
            "entries": [{"name": "scripts/EXEC.DAT", "size": len(exec_bytes)}],
        }

    def extract_selected(path: Path, output: Path, names: list[str]):
        assert path == root / "data" / "packed.bin"
        assert names == ["scripts/EXEC.DAT"]
        target = output / "scripts" / "EXEC.DAT"
        target.parent.mkdir(parents=True)
        target.write_bytes(exec_bytes)
        return {
            "success": True,
            "files_extracted": 1,
            "files": [{"name": "scripts/EXEC.DAT", "output": "scripts/EXEC.DAT"}],
        }

    monkeypatch.setattr("kotobridge.engines.malie.garbro.inspect_archive", inspect_archive)
    monkeypatch.setattr("kotobridge.engines.malie.garbro.extract_selected", extract_selected)

    def fake_engine_host(args: list[str], timeout: int = 1800):
        assert args[0] == "malie-extract"
        assert Path(args[1]).read_bytes() == exec_bytes
        Path(args[2]).write_text(
            '{"kind":"dialogue","index":7,"source":"こんにちは","context":"Malie dialogue"}\n',
            encoding="utf-8",
        )
        return {"success": True, "rows": 1}

    monkeypatch.setattr("kotobridge.engines.malie._run_host", fake_engine_host)

    project = Project.scan(root)

    assert project.engine_id == "malie"
    assert len(project.entries) == 1
    assert project.entries[0].source == "こんにちは"
    assert project.entries[0].file == "data/packed.bin"
    assert project.entries[0].locator == [
        "malie-vm-garbro-archive",
        "data/packed.bin",
        "scripts/EXEC.DAT",
        "dialogue",
        7,
    ]
    assert "GARbro SyntheticArchive" in project.entries[0].context


def test_garbro_only_malie_archive_is_not_exported_without_validated_writer(tmp_path: Path):
    root = tmp_path / "MalieGame"
    root.mkdir()
    entry = TranslationEntry.build(
        "こんにちは",
        "data/packed.bin",
        [
            "malie-vm-garbro-archive",
            "data/packed.bin",
            "scripts/EXEC.DAT",
            "dialogue",
            7,
        ],
        "Malie dialogue",
        "Hello",
    )

    try:
        MalieAdapter().export_patch_files(root, tmp_path / "stage", [entry], "EN-US")
    except ValueError as exc:
        assert "does not yet have a validated writer" in str(exc)
    else:
        raise AssertionError("GARbro-only archive entries must not be silently exported.")
