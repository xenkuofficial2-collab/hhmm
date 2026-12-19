from __future__ import annotations

from pathlib import Path

import pytest

from kotobridge.engines.archive_inspector import (
    HEADER_BYTES,
    identify_archive_candidate,
    load_source_inventory,
    scan_folder,
)


@pytest.mark.parametrize(
    ("name", "header", "format_name", "engine"),
    [
        ("script.xp3", bytes.fromhex("58 50 33 0D 0A 20 0A 1A 8B 67 01") + b"payload", "XP3", "KiriKiri"),
        ("resources.lib", b"LIB\0" + b"payload", "LIB", "Malie"),
        ("resources.lbu", b"LIBU" + b"payload", "LIBU", "Malie"),
        ("story.rpa", b"RPA-3.0 " + b"payload", "RPA", "RenPy"),
        ("data.ypf", b"YPF\0" + b"payload", "YPF", "YuRis"),
        ("image.npa", bytes.fromhex("4E 50 41 01") + b"payload", "NPA", "NitroPlus"),
        ("data.afa", b"AFAH" + b"payload", "AFA", "AliceSoft"),
        ("data.dat", b"CsPack2" + b"payload", "CSPACK", "CatSystem"),
        ("bg.arc", b"Pack" + b"payload", "BGI-PACK", "Ethornell"),
    ],
)
def test_known_garbro_signatures_are_reported_as_candidates(
    tmp_path: Path, name: str, header: bytes, format_name: str, engine: str
):
    path = tmp_path / name
    path.write_bytes(header)

    candidate = identify_archive_candidate(path)

    assert candidate is not None
    assert candidate.format_name == format_name
    assert candidate.engine_family == engine
    assert candidate.confidence == "Signature candidate"
    assert candidate.size == len(header)


def test_extension_only_hint_is_not_misreported_as_signature_match(tmp_path: Path):
    path = tmp_path / "unknown.dat"
    path.write_bytes(b"not a known archive signature")

    candidate = identify_archive_candidate(path)

    assert candidate is not None
    assert candidate.confidence == "Extension candidate only"
    assert candidate.engine_family == "Ambiguous"
    assert "no indexed signature matched" in candidate.evidence


def test_unknown_extension_and_signature_is_not_listed(tmp_path: Path):
    path = tmp_path / "opaque.bin"
    path.write_bytes(b"unrecognised bytes")

    assert identify_archive_candidate(path) is None


def test_inspector_reads_only_a_small_header_and_reports_full_file_size(tmp_path: Path):
    path = tmp_path / "large.xp3"
    payload = bytes.fromhex("58 50 33 0D 0A 20 0A 1A 8B 67 01") + b"x" * (2 * 1024 * 1024)
    path.write_bytes(payload)

    candidate = identify_archive_candidate(path)

    assert candidate is not None
    assert candidate.size == len(payload)
    assert HEADER_BYTES == 64
    assert candidate.confidence == "Signature candidate"


def test_scan_folder_is_metadata_only_and_obeys_file_limit(tmp_path: Path):
    (tmp_path / "a.bin").write_bytes(b"unknown")
    (tmp_path / "b.xp3").write_bytes(bytes.fromhex("58 50 33 0D 0A 20 0A 1A 8B 67 01"))
    (tmp_path / "c.dat").write_bytes(b"unknown dat")

    report = scan_folder(tmp_path, max_files=2)

    assert report.files_scanned == 2
    assert report.limit_reached is True
    assert [item.relative_path for item in report.candidates] == ["b.xp3"]
    assert report.source_module_count > 300


def test_scan_folder_indexes_nested_relative_paths(tmp_path: Path):
    nested = tmp_path / "data" / "archives"
    nested.mkdir(parents=True)
    (nested / "script.rpa").write_bytes(b"RPA-2.0 " + b"index")

    report = scan_folder(tmp_path)

    assert report.files_scanned == 1
    assert len(report.candidates) == 1
    assert report.candidates[0].relative_path == "data/archives/script.rpa"


def test_garbro_source_inventory_contains_upstream_module_links():
    inventory = load_source_inventory()

    assert len(inventory) > 300
    assert any(item["source_file"] == "Malie/ArcLIB.cs" for item in inventory)
    assert any(item["source_file"] == "KiriKiri/ArcXP3.cs" for item in inventory)
    assert all(item["source_url"].startswith("https://github.com/morkt/GARbro/") for item in inventory)


def test_scan_rejects_a_file_as_root(tmp_path: Path):
    file_path = tmp_path / "not-a-folder.bin"
    file_path.write_bytes(b"data")

    with pytest.raises(NotADirectoryError):
        scan_folder(file_path)
