"""Reference checks against GARbro's own Camellia tables and Malie scheme database.

The original S4 table bug (a shift instead of a rotate) survived because the older tests
only looked at table indices 0 and 1 and at encrypt/decrypt round trips, which cannot see a
mistake that is applied symmetrically.  These tests pin the *entire* tables and a set of
known-answer vectors computed with a literal port of GARbro's ``Camellia.DecryptBlock``
(morkt/GARbro, MIT), so they are independent of this code base.
"""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pytest

from kotobridge.engines.malie import MalieAdapter
from kotobridge.engines.malie_archive import EncryptedMalieArchive
from kotobridge.engines.malie_camellia import (
    KAMINOYU_PROFILE,
    MalieCamelliaProfile,
    _T1,
    _T2,
    _T3,
    _T4,
    candidate_profiles,
    decrypt_block,
    known_profiles,
)
from kotobridge.engines.malie_cfi import MalieCfiProfile
from kotobridge.engines.malie_cipher import decrypt_malie_block, detect_profile, encrypt_malie_block
from tests.test_malie_encrypted_archive import build_encrypted_libp

# SHA-256 of each GARbro table (SBOX1_1110 .. SBOX4_4404) packed as 256 little-endian uint32.
GARBRO_TABLE_SHA256 = (
    "ab60eebc1b8bf85ad5af219745eea4317e0c780d22675f7a33a0929a34d17de5",
    "9c28ef1a620e00413bbfc7e6ed40092033a3c250583dd7fad355d2a306a7427b",
    "c199d37d9a06a0f4c75f70a8abd3d0c2faeb17b255174c5e67392d81cf5ff0ec",
    "1b993d34192a33eb10cee61c1093a6fe7d3d4b41f751f550cf8515dc4a215207",
)

# (offset, ciphertext, plaintext) produced by a literal port of GARbro's Camellia.DecryptBlock
# with the Kaminoyu key from GARbro's Formats.dat.
KAMINOYU_VECTORS = (
    (0x00000, "a54dca182530bb1d6d132cded6237b2e", "7667e45bddcff1260ea0294a2c678f37"),
    (0x00010, "d91e3f721fcb1971174494d6493c9d5c", "1894c068c22690937b2cc66dbcb752f8"),
    (0x01000, "3460be31201e69fedaa0eee8b9997f5c", "2d20a556e0a8c16eeb760025fe8fcb50"),
    (0x12340, "7c2999fdafe593253cd654af4dfad714", "e8e229c241b9cb01f46fe3008933798e"),
    (0x0FFF0, "27a0aeb3fee9232f8af2211f9ee491c5", "0f0d63bdf2749e697eaf71f972e29cc0"),
)


def test_camellia_tables_match_garbro_entry_for_entry():
    tables = (_T1, _T2, _T3, _T4)
    digests = tuple(hashlib.sha256(struct.pack("<256I", *table)).hexdigest() for table in tables)
    assert digests == GARBRO_TABLE_SHA256


def test_s4_uses_a_byte_rotation_for_indices_above_0x7f():
    # Regression: a plain shift gave 0x70700070 here instead of GARbro's 0x82820082.
    assert _T4[0x80] == 0x82820082
    assert _T4[0x81] == 0xECEC00EC


@pytest.mark.parametrize(("offset", "cipher_hex", "plain_hex"), KAMINOYU_VECTORS)
def test_kaminoyu_block_decrypt_matches_garbro_known_answers(offset, cipher_hex, plain_hex):
    assert decrypt_block(bytes.fromhex(cipher_hex), offset, KAMINOYU_PROFILE).hex() == plain_hex


def test_encrypt_is_the_exact_inverse_of_garbro_decrypt():
    for offset, cipher_hex, plain_hex in KAMINOYU_VECTORS:
        assert encrypt_malie_block(bytes.fromhex(plain_hex), offset, KAMINOYU_PROFILE).hex() == cipher_hex


def test_garbro_scheme_database_is_loaded():
    profiles = known_profiles()
    assert len(profiles) >= 43
    assert any(isinstance(p, MalieCamelliaProfile) for p in profiles)
    assert any(isinstance(p, MalieCfiProfile) for p in profiles)
    assert len({p.name.casefold() for p in profiles}) == len(profiles)
    names = {p.name for p in profiles}
    assert {"Kaminoyu", "Dies irae", "Majino Complex", "Sora no Baroque"} <= names
    for profile in profiles:
        assert profile.alignment in (1024, 4096)
        if isinstance(profile, MalieCamelliaProfile):
            assert len(profile.key) == 52
        else:
            assert len(profile.key) == 32 and len(profile.rotate_key) == 4


def test_every_known_scheme_is_detected_from_its_own_encrypted_header(tmp_path: Path):
    header = b"LIBP" + struct.pack("<II", 2, 1) + bytes(4)
    for profile in known_profiles():
        path = tmp_path / "data1.dat"
        path.write_bytes(encrypt_malie_block(header, 0, profile) + bytes(16))
        detected = detect_profile(path, known_profiles())
        assert detected is not None, profile.name
        assert decrypt_malie_block(path.read_bytes()[:16], 0, detected)[:4] == b"LIBP"
        if detected.name != profile.name:
            # Titles can share a scheme; then the key material must be identical.
            assert detected.key == profile.key


def test_detect_profile_rejects_random_data(tmp_path: Path):
    path = tmp_path / "data1.dat"
    path.write_bytes(bytes(range(256)))
    assert detect_profile(path, known_profiles()) is None


def test_candidate_profiles_put_folder_match_first(tmp_path: Path):
    ordered = candidate_profiles(tmp_path / "Dies irae")
    assert ordered[0].name == "Dies irae"
    assert len(ordered) == len(known_profiles())


def test_archive_is_recognised_by_content_when_folder_name_is_not_the_title(tmp_path: Path):
    root = tmp_path / "My Translation Copy"  # not named after the game
    (root / "data").mkdir(parents=True)
    (root / "data" / "data1.dat").write_bytes(build_encrypted_libp([
        ("exec.dat", b"script"),
        ("bgm.dat", b"audio"),
    ]))
    diagnostics: list[str] = []

    result = MalieAdapter._archives_with_exec(root, ["data/data1.dat"], profile_diagnostics=diagnostics)

    assert len(result) == 1
    relative, archive, exec_names = result[0]
    assert isinstance(archive, EncryptedMalieArchive)
    assert archive.profile.name == "Kaminoyu"
    assert exec_names == ["exec.dat"]
    assert any("matched the Kaminoyu" in line for line in diagnostics)
