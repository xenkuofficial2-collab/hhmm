import os
from pathlib import Path

import pytest

from kotobridge.engines.native_engine import (
    ENGINE_DEFINITIONS,
    _host_executable,
    _run_host,
    get_native_engine,
)


@pytest.mark.skipif(os.name != "nt", reason="The bundled native engine host is a Windows executable.")
def test_python_and_native_engine_catalogs_stay_in_sync():
    try:
        _host_executable()
    except RuntimeError:
        pytest.skip("The self-contained engine host has not been published in this source checkout.")

    report = _run_host(["catalog"])

    assert report["success"] is True
    python_ids = {item.engine_id for item in ENGINE_DEFINITIONS}
    native_ids = {item["id"] for item in report["engines"]}
    assert python_ids == native_ids
    assert len(native_ids) == 31


@pytest.mark.skipif(os.name != "nt", reason="The bundled native engine host is a Windows executable.")
def test_bundled_engine_host_extracts_and_reinserts_plain_tjs(tmp_path: Path):
    try:
        _host_executable()
    except RuntimeError:
        pytest.skip("The self-contained engine host has not been published in this source checkout.")

    game = tmp_path / "TJS test game"
    game.mkdir()
    source = game / "scene.tjs"
    original_text = 'var message = "こんにちは";\n'
    source.write_bytes(original_text.encode("cp932"))

    adapter = get_native_engine(game, "kirikiri-tjs")
    entries = adapter.extract(game)

    assert len(entries) == 1
    assert entries[0].source == "こんにちは"
    assert entries[0].file == "scene.tjs"
    entries[0].target = "Hello from KotoBridge"

    staging = tmp_path / "patch-stage"
    written = adapter.export_patch_files(game, staging, entries, "EN-US")

    assert written == ["scene.tjs"]
    assert (staging / "scene.tjs").read_bytes().decode("cp932") == (
        'var message = "Hello from KotoBridge";\n'
    )
    # The extraction and native reinsertion pipeline must leave the source
    # installation untouched.
    assert source.read_bytes() == original_text.encode("cp932")
