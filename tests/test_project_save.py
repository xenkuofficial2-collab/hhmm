import json
from pathlib import Path

from kotobridge.models import TranslationEntry
from kotobridge.project import Project


def make_project(tmp_path: Path, count=3):
    entries = [TranslationEntry.build(f"JP{i}", "a.ks", [i], "") for i in range(count)]
    entries[0].target = "EN0"
    return Project(tmp_path, "kag", "KAG", entries, project_name="Demo")


def test_save_is_atomic_and_round_trips(tmp_path):
    path = tmp_path / "demo.kotobridge.json"
    make_project(tmp_path).save(path)
    assert not list(tmp_path.glob("*.tmp"))
    loaded = Project.load(path)
    assert [e.target for e in loaded.entries] == ["EN0", "", ""]
    json.loads(path.read_text(encoding="utf-8"))


def test_summary_sidecar_avoids_parsing_the_whole_project(tmp_path):
    path = tmp_path / "demo.kotobridge.json"
    make_project(tmp_path).save(path)
    # Corrupt the entries: a summary read must not need them.
    path.write_text("not json", encoding="utf-8")
    meta = Project.summary_path(path)
    meta.touch()
    info = Project.read_summary(path)
    assert info["total"] == 3 and info["pending"] == 2 and info["project_name"] == "Demo"


def test_summary_falls_back_to_full_load_when_sidecar_missing(tmp_path):
    path = tmp_path / "demo.kotobridge.json"
    make_project(tmp_path).save(path)
    Project.summary_path(path).unlink()
    assert Project.read_summary(path)["total"] == 3
    assert Project.summary_path(path).exists()
