import json
import os
from pathlib import Path

import pytest

from kotobridge.engines.malie_camellia import KAMINOYU_PROFILE, encrypt_block, profile_for_game
from kotobridge.engines import malie_keyfinder as kf


def _archive(path: Path, signature: bytes = b"LIBP") -> Path:
    header = encrypt_block(signature + bytes(12), 0, KAMINOYU_PROFILE)
    path.write_bytes(header + os.urandom(4096))
    return path


def _dump(path: Path, offset: int, key=KAMINOYU_PROFILE.key) -> Path:
    blob = bytearray(os.urandom(300_000))
    blob[offset:offset + 208] = b"".join(w.to_bytes(4, "little") for w in key)
    path.write_bytes(bytes(blob))
    return path


def test_known_key_has_expected_structure():
    k = KAMINOYU_PROFILE.key
    assert all(k[a] == k[b] for a, b in kf._RELATIONS)


@pytest.mark.parametrize("offset", [4096, 4098, 100_001])  # aligned and unaligned positions
def test_finds_key_in_dump(tmp_path, offset):
    archive = _archive(tmp_path / "data1.dat")
    result = kf.find_malie_key([archive], dump=_dump(tmp_path / "x.dmp", offset), chunk_size=64_000)
    assert result is not None
    assert result.profile.key == KAMINOYU_PROFILE.key
    assert result.matched_archives == ["data1.dat"]


def test_wrong_archive_is_not_matched(tmp_path):
    other = tmp_path / "data2.dat"
    other.write_bytes(os.urandom(8192))
    assert kf.find_malie_key([other], dump=_dump(tmp_path / "x.dmp", 4096)) is None


def test_padding_and_zeros_are_not_candidates():
    assert list(kf.candidate_keys(bytes(100_000))) == []
    assert list(kf.candidate_keys(b"\xcc" * 100_000)) == []


def test_write_profile_round_trips(tmp_path):
    result = kf.KeyFinderResult(KAMINOYU_PROFILE, ["a"], [], "test")
    game = tmp_path / "MyGame"
    game.mkdir()
    path = kf.write_profile(game, result)
    assert json.loads(path.read_text())["key"] == list(KAMINOYU_PROFILE.key)
    loaded = profile_for_game(game)
    assert loaded.key == KAMINOYU_PROFILE.key and loaded.alignment == 4096


def test_structure_filter_holds_for_every_known_camellia_scheme():
    from kotobridge.engines.malie_camellia import MalieCamelliaProfile, known_profiles
    schemes = [p for p in known_profiles() if isinstance(p, MalieCamelliaProfile)]
    assert len(schemes) > 10
    for profile in schemes:
        assert all(profile.key[a] == profile.key[b] for a, b in kf._RELATIONS), profile.name
