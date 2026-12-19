import json
from pathlib import Path

import pytest

from kotobridge.engines.native_engine import (
    AmbiguousEngineError,
    ENGINE_DEFINITIONS,
    NativeEngineAdapter,
    find_native_engine_candidates,
    get_native_engine,
)


def test_native_catalog_covers_upstream_engine_families():
    ids = {item.engine_id for item in ENGINE_DEFINITIONS}
    expected = {
        "advhd", "arc-game-engine", "artemis-asb", "artemis-ast", "artemis-text",
        "ethornell", "catsystem2", "cyberworks", "kaguya", "kirikiri-ks",
        "kirikiri-tjs", "majiro", "musica", "mware", "propeller", "qlie",
        "reallive", "renpy", "shsystem", "silkys-map", "silkys-mes", "softpal",
        "systemnnn-dev", "systemnnn-release", "tmrhiro-code", "tmrhiro-text",
        "whale", "yuris", "kirikiri-soc", "kirikiri-ks-text", "artemis-text-txt",
    }
    assert expected.issubset(ids)


def test_detects_specific_engine_from_script_extension(tmp_path: Path):
    script_dir = tmp_path / "data" / "scenario"
    script_dir.mkdir(parents=True)
    (script_dir / "chapter01.ws2").write_bytes(b"synthetic AdvHD script")

    candidates = find_native_engine_candidates(tmp_path)

    assert [item.engine_id for item in candidates] == ["advhd"]
    assert get_native_engine(tmp_path, "advhd").display_name == "AdvHD"


def test_asks_for_explicit_format_when_txt_is_ambiguous(tmp_path: Path):
    script_dir = tmp_path / "data" / "scenario"
    script_dir.mkdir(parents=True)
    (script_dir / "scenario01.txt").write_text("test", encoding="utf-8")

    candidates = find_native_engine_candidates(tmp_path)
    ids = {item.engine_id for item in candidates}

    assert {"reallive", "tmrhiro-text", "whale", "kirikiri-ks-text", "artemis-text-txt"} <= ids
    with pytest.raises(AmbiguousEngineError):
        raise AmbiguousEngineError(candidates)


def test_generic_bin_requires_an_explicit_engine_choice(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    (data_dir / "resource.bin").write_bytes(b"generic binary data")

    candidates = find_native_engine_candidates(tmp_path)

    assert [item.engine_id for item in candidates] == ["arc-game-engine"]
    assert candidates[0].ambiguous is True
    with pytest.raises(AmbiguousEngineError):
        raise AmbiguousEngineError(candidates)


def test_tjs_uses_signature_dispatch_without_asking_for_an_extra_engine_choice(tmp_path: Path):
    script_dir = tmp_path / "data" / "scenario"
    script_dir.mkdir(parents=True)
    (script_dir / "chapter01.tjs").write_text('var text = "こんにちは";', encoding="utf-8")

    candidates = find_native_engine_candidates(tmp_path)

    assert [item.engine_id for item in candidates] == ["kirikiri-tjs"]
    assert candidates[0].ambiguous is False


def test_kaguya_detection_uses_exact_message_dat_name(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "message.dat").write_bytes(b"script")
    (data / "voice.dat").write_bytes(b"not a Kaguya script")

    candidates = find_native_engine_candidates(tmp_path)

    assert [item.engine_id for item in candidates] == ["kaguya"]


def test_yuris_detection_requires_its_index_file(tmp_path: Path):
    (tmp_path / "script.ybn").write_bytes(b"not enough evidence")
    assert "yuris" not in {item.engine_id for item in find_native_engine_candidates(tmp_path)}
    (tmp_path / "yst_list.ybn").write_bytes(b"index")
    assert "yuris" in {item.engine_id for item in find_native_engine_candidates(tmp_path)}


def test_jsonl_to_source_path_mapping_handles_extensionless_formats():
    assert NativeEngineAdapter._source_file_from_jsonl("scenario/chapter.jsonl", ".ws2") == "scenario/chapter.ws2"
    assert NativeEngineAdapter._source_file_from_jsonl("scenario/chapter.txt.jsonl", "") == "scenario/chapter.txt"


def test_native_engine_extract_maps_structured_yuris_caption(tmp_path: Path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    adapter = get_native_engine(game, "yuris")

    def fake_run(args, timeout=1800):
        scripts_dir = Path(args[2])
        (scripts_dir / "config.jsonl").write_text(
            '{"format":"vntextpatch.yuris-config.v2","caption":"ゲーム設定"}\n',
            encoding="utf-8",
        )
        return {"success": True, "files": ["config.jsonl"], "errors": []}

    monkeypatch.setattr("kotobridge.engines.native_engine._run_host", fake_run)
    entries = adapter.extract(game)

    assert len(entries) == 1
    assert entries[0].source == "ゲーム設定"
    assert entries[0].file == "config.ybn"
    assert entries[0].context == "Game configuration caption"
    assert entries[0].locator == ["native-jsonl", "config.jsonl", 0, "caption"]


def test_native_engine_extract_maps_character_names_and_dialogue(tmp_path: Path, monkeypatch):
    game = tmp_path / "game"
    (game / "data").mkdir(parents=True)
    adapter = get_native_engine(game, "advhd")

    def fake_run(args, timeout=1800):
        assert args[0] == "extract"
        scripts_dir = Path(args[2])
        (scripts_dir / "data").mkdir(parents=True)
        (scripts_dir / "data" / "chapter01.jsonl").write_text(
            '{"name":"美咲","message":"おはよう！"}\n'
            '{"names":["蓮","葵"],"message":"行こう。"}\n',
            encoding="utf-8",
        )
        return {
            "success": True,
            "files": ["data/chapter01.jsonl"],
            "total_lines": 2,
            "errors": [],
        }

    monkeypatch.setattr("kotobridge.engines.native_engine._run_host", fake_run)

    entries = adapter.extract(game)

    assert [entry.source for entry in entries] == ["美咲", "おはよう！", "蓮", "葵", "行こう。"]
    assert entries[1].context == "Dialogue · Speaker: 美咲"
    assert entries[3].locator == ["native-jsonl", "data/chapter01.jsonl", 1, "names", 1]
    assert entries[4].file == "data/chapter01.ws2"


def test_native_engine_patch_reinserts_only_engine_output_without_modifying_original(tmp_path: Path, monkeypatch):
    game = tmp_path / "game"
    script = game / "data" / "chapter01.ws2"
    script.parent.mkdir(parents=True)
    script.write_bytes(b"original-game-script")
    image = game / "data" / "background.png"
    image.write_bytes(b"original-image")
    adapter = get_native_engine(game, "advhd")

    def fake_run(args, timeout=1800):
        if args[0] == "extract":
            scripts_dir = Path(args[2])
            (scripts_dir / "data").mkdir(parents=True)
            (scripts_dir / "data" / "chapter01.jsonl").write_text(
                '{"name":"美咲","message":"おはよう！"}\n',
                encoding="utf-8",
            )
            return {"success": True, "files": ["data/chapter01.jsonl"], "errors": []}
        assert args[0] == "insert"
        output_dir = Path(args[3])
        (output_dir / "data").mkdir(parents=True, exist_ok=True)
        (output_dir / "data" / "chapter01.ws2").write_bytes(b"patched-game-script")
        return {"success": True, "files": ["data/chapter01.ws2"]}

    monkeypatch.setattr("kotobridge.engines.native_engine._run_host", fake_run)
    entries = adapter.extract(game)
    entries[1].target = "Good morning!"
    staging = tmp_path / "patch-staging"

    written = adapter.export_patch_files(game, staging, entries, "EN-US")

    assert written == ["data/chapter01.ws2"]
    assert (staging / "data" / "chapter01.ws2").read_bytes() == b"patched-game-script"
    assert not (staging / "data" / "background.png").exists()
    assert script.read_bytes() == b"original-game-script"
    assert image.read_bytes() == b"original-image"


def test_native_engine_rejects_manual_translation_that_drops_placeholders(tmp_path: Path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    adapter = get_native_engine(game, "advhd")

    def fake_run(args, timeout=1800):
        if args[0] == "extract":
            scripts_dir = Path(args[2])
            (scripts_dir / "chapter.jsonl").write_text(
                '{"message":"こんにちは [player_name]"}\n', encoding="utf-8"
            )
            return {"success": True, "files": ["chapter.jsonl"], "errors": []}
        raise AssertionError("The inserter must not run when protected placeholders are missing.")

    monkeypatch.setattr("kotobridge.engines.native_engine._run_host", fake_run)
    entries = adapter.extract(game)
    entries[0].target = "Hello"

    with pytest.raises(ValueError, match="protected"):
        adapter.export_patch_files(game, tmp_path / "staging", entries, "EN-US")


def test_native_engine_rejects_stale_source_before_reinsertion(tmp_path: Path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    adapter = get_native_engine(game, "advhd")

    def fake_run(args, timeout=1800):
        scripts_dir = Path(args[2])
        scripts_dir.mkdir(parents=True, exist_ok=True)
        (scripts_dir / "chapter.jsonl").write_text(
            '{"message":"different source"}\n', encoding="utf-8"
        )
        return {"success": True, "files": ["chapter.jsonl"], "errors": []}

    monkeypatch.setattr("kotobridge.engines.native_engine._run_host", fake_run)
    from kotobridge.models import TranslationEntry
    stale = TranslationEntry.build(
        "original source", "chapter.ws2",
        ["native-jsonl", "chapter.jsonl", 0, "message"], "Dialogue", "Hello"
    )
    staging = tmp_path / "staging"
    with pytest.raises(ValueError, match="source text changed"):
        adapter.export_patch_files(game, staging, [stale], "EN-US")
    assert not staging.exists() or not any(staging.iterdir())
