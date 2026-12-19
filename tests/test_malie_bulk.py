import os
import random
import time

import pytest

from kotobridge.engines import malie_bulk
from kotobridge.engines.malie_camellia import MalieCamelliaProfile, known_profiles
from kotobridge.engines.malie_cipher import decrypt_malie_block, encrypt_malie_block


def _reference(data: bytes, start: int, profile, decrypt: bool) -> bytes:
    fn = decrypt_malie_block if decrypt else encrypt_malie_block
    return b"".join(fn(data[i:i + 16], start + i, profile) for i in range(0, len(data), 16))


def _sample_profiles():
    profiles = list(known_profiles())
    cam = [p for p in profiles if isinstance(p, MalieCamelliaProfile)][:3]
    cfi = [p for p in profiles if not isinstance(p, MalieCamelliaProfile)][:3]
    assert cam and cfi, "bundled schemes should contain both Camellia and CFI profiles"
    return cam + cfi


@pytest.mark.parametrize("start", [0, 16, 0x1000, 0x12340, 0xFFFFFF0])
def test_bulk_matches_reference(start):
    rng = random.Random(start)
    data = bytes(rng.randrange(256) for _ in range(16 * 70))
    for profile in _sample_profiles():
        assert malie_bulk.decrypt_range(data, start, profile) == _reference(data, start, profile, True), profile.name
        assert malie_bulk.encrypt_range(data, start, profile) == _reference(data, start, profile, False), profile.name


def test_bulk_roundtrip_and_speed():
    profile = _sample_profiles()[0]
    data = os.urandom(8 * 1024 * 1024)
    began = time.perf_counter()
    encrypted = malie_bulk.encrypt_range(data, 0x2000, profile)
    assert malie_bulk.decrypt_range(encrypted, 0x2000, profile) == data
    elapsed = time.perf_counter() - began
    # 16 MiB processed; pure Python needs ~20 s for this.
    assert elapsed < 6.0, f"bulk cipher too slow: {elapsed:.2f}s"


def test_bulk_rejects_misaligned():
    profile = _sample_profiles()[0]
    with pytest.raises(ValueError):
        malie_bulk.decrypt_range(b"\0" * 16, 8, profile)
    with pytest.raises(ValueError):
        malie_bulk.decrypt_range(b"\0" * 15, 0, profile)
