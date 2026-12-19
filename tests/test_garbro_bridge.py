from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from kotobridge import garbro


def test_extract_selected_requires_at_least_one_entry(tmp_path: Path):
    archive = tmp_path / "sample.lib"
    archive.write_bytes(b"fixture")

    with pytest.raises(garbro.GarbroError, match="Select at least one"):
        garbro.extract_selected(archive, tmp_path / "out", [])


def test_inspect_archive_uses_structured_garbro_response(tmp_path: Path, monkeypatch):
    archive = tmp_path / "sample.lib"
    archive.write_bytes(b"fixture")
    monkeypatch.setattr(garbro, "_find_host", lambda: tmp_path / "fake-host.exe")

    expected = {
        "success": True,
        "format": {"tag": "LIB", "can_write": False},
        "entry_count": 1,
        "entries": [{"name": "exec.dat", "size": 12, "offset": 64, "type": "binary"}],
    }

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, json.dumps(expected), "")

    monkeypatch.setattr(garbro.subprocess, "run", fake_run)

    result = garbro.inspect_archive(archive)

    assert result == expected


def test_extract_selected_writes_a_manifest_and_cleans_it_up(tmp_path: Path, monkeypatch):
    archive = tmp_path / "sample.lib"
    archive.write_bytes(b"fixture")
    output = tmp_path / "extracted"
    monkeypatch.setattr(garbro, "_find_host", lambda: tmp_path / "fake-host.exe")
    seen_manifest = {}

    def fake_run(command, **kwargs):
        manifest = Path(command[4])
        seen_manifest["path"] = manifest
        seen_manifest["names"] = json.loads(manifest.read_text(encoding="utf-8"))
        assert command[1] == "extract-selected"
        assert command[2] == str(archive.resolve())
        assert command[3] == str(output.resolve())
        response = {
            "success": True,
            "files_extracted": 2,
            "total_bytes": 123,
            "files": [],
        }
        return subprocess.CompletedProcess(command, 0, json.dumps(response), "")

    monkeypatch.setattr(garbro.subprocess, "run", fake_run)

    result = garbro.extract_selected(archive, output, ["exec.dat", "script.ks"])

    assert result["success"] is True
    assert seen_manifest["names"] == ["exec.dat", "script.ks"]
    assert not seen_manifest["path"].exists()


def test_extract_selected_rejects_nonempty_output_folder(tmp_path: Path):
    archive = tmp_path / "sample.lib"
    archive.write_bytes(b"fixture")
    output = tmp_path / "out"
    output.mkdir()
    (output / "existing.txt").write_text("keep", encoding="utf-8")

    with pytest.raises(garbro.GarbroError, match="new or empty"):
        garbro.extract_selected(archive, output, ["exec.dat"])


def test_host_response_errors_are_reported(tmp_path: Path, monkeypatch):
    archive = tmp_path / "sample.lib"
    archive.write_bytes(b"fixture")
    monkeypatch.setattr(garbro, "_find_host", lambda: tmp_path / "fake-host.exe")

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            3,
            json.dumps({"success": False, "error": "No GARbro reader accepted this file."}),
            "",
        )

    monkeypatch.setattr(garbro.subprocess, "run", fake_run)

    with pytest.raises(garbro.GarbroError, match="No GARbro reader accepted"):
        garbro.inspect_archive(archive)
