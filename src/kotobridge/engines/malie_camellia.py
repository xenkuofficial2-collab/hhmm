from __future__ import annotations

import json
import os
import struct
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import BinaryIO

from kotobridge.engines.malie_cfi import MalieCfiProfile


_MASK32 = 0xFFFFFFFF
_BLOCK_SIZE = 16
_CAMELLIA_SBOX1 = bytes.fromhex(
    "70822cecb327c0e5e4855735ea0cae4123ef6b934519a521ed0e4f4e1d6592bd86b8af8f7ceb1fce3e30dc5f5ec50b1aa6e139cad5475d3dd9015ad651566c4d8b0d9a66fbccb02d74122b20f0b18499df4ccbc2347e76056db7a931d11704d714583a61de1b111c320f9c165318f222fe44cfb2c3b57a912408e8a860fc6950aad0a07da1896297545b1e95e0ff64d210c40048a3f775db8a03e6da093fdd94875c8302cd4a90337367f6f39d7fbfe2529bd826c837c63b81966f4b13be632ee979a78c9f6ebc8e29f5f9b62ffdb4597898066ae74671bad425ab4288a28dfa7207b955f8eeac0a36492a683c38f1a44028d37bbbc943c115e3adf477c7809e"
)


@dataclass(frozen=True, slots=True)
class MalieCamelliaProfile:
    """A game-specific Malie archive profile with a pre-expanded Camellia key."""

    name: str
    alignment: int
    key: tuple[int, ...]


# Profile metadata is data only; no implementation code from the profile source is included.
# Confirm every candidate by decrypting and validating the LIBP index before exposing entries.
KAMINOYU_PROFILE = MalieCamelliaProfile(
    name="Kaminoyu",
    alignment=4096,
    key=(
        1298342182, 3541077359, 3105789825, 135071988, 966276517, 462987835, 648780453, 1026864438, 2222597809, 2425579912, 1186454671, 1270907910, 1520114892, 450006476, 1360892757, 3444743834, 1330457933, 2389052777, 1189488782, 3383420585, 3538952449, 2703133100, 1680136802, 296613667, 3997672928, 1107509821, 112501619, 340223189, 3383420585, 1330457933, 2389052777, 1189488782, 1186454671, 1270907910, 2222597809, 2425579912, 3541077359, 3105789825, 135071988, 1298342182, 462987835, 648780453, 1026864438, 966276517, 1112385057, 450851389, 788664346, 300456646, 1800025905, 1148603735, 894073449, 1785492272
    ),
)

_PROFILES = {KAMINOYU_PROFILE.name.casefold(): KAMINOYU_PROFILE}


@lru_cache(maxsize=1)
def known_profiles() -> tuple[MalieCamelliaProfile | MalieCfiProfile, ...]:
    """Every Malie title scheme GARbro knows (Camellia and CFI), loaded from bundled data.

    The data comes from GARbro's MIT-licensed ``Formats.dat`` via
    ``scripts/export_garbro_malie_schemes.py``.  Profiles are only candidates: an
    archive is accepted after its decrypted header *and* directory validate.
    """
    profiles: list[MalieCamelliaProfile | MalieCfiProfile] = [KAMINOYU_PROFILE]
    try:
        resource = files("kotobridge").joinpath("data").joinpath("malie_schemes.json")
        payload = json.loads(resource.read_text(encoding="utf-8"))
        schemes = payload["schemes"]
    except (OSError, ValueError, KeyError):
        return tuple(profiles)
    seen = {KAMINOYU_PROFILE.name.casefold()}
    for name, entry in schemes.items():
        if name.casefold() in seen:
            continue
        seen.add(name.casefold())
        try:
            alignment = int(entry["alignment"])
            if entry["algorithm"] == "camellia":
                key = tuple(int(v) for v in entry["key"])
                if len(key) == 52:
                    profiles.append(MalieCamelliaProfile(name=name, alignment=alignment, key=key))
            elif entry["algorithm"] == "cfi":
                key_bytes = bytes.fromhex(entry["key"])
                rotate = tuple(int(v) for v in entry["rotate_key"])
                if len(key_bytes) == 32 and len(rotate) == 4:
                    profiles.append(
                        MalieCfiProfile(name=name, alignment=alignment, key=key_bytes, rotate_key=rotate)
                    )
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(profiles)


def _load_custom_profile(root: Path) -> MalieCamelliaProfile | MalieCfiProfile | None:
    profile_path = root / "kotobridge-malie-profile.json"
    if not profile_path.exists():
        return None
    if profile_path.is_symlink() or not profile_path.is_file():
        raise ValueError("The custom Malie profile must be a regular, non-symlink JSON file.")
    if profile_path.stat().st_size > 16 * 1024:
        raise ValueError("The custom Malie profile exceeds the 16 KiB size limit.")
    try:
        data = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read the custom Malie profile: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("The custom Malie profile must contain a JSON object.")

    name = data.get("name")
    algorithm = data.get("algorithm")
    alignment = data.get("alignment")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise ValueError("The custom Malie profile requires a name of 1–100 characters.")
    if algorithm not in ("camellia", "cfi"):
        raise ValueError("The custom Malie profile algorithm must be 'camellia' or 'cfi'.")
    if (
        isinstance(alignment, bool) or not isinstance(alignment, int)
        or alignment < 1024 or alignment > 16 * 1024 * 1024
        or alignment & (alignment - 1)
    ):
        raise ValueError("The custom Malie profile alignment must be a power of two from 1 KiB to 16 MiB.")

    if algorithm == "camellia":
        key = data.get("key")
        if (
            not isinstance(key, list) or len(key) != 52
            or any(isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF for value in key)
        ):
            raise ValueError("A Camellia profile requires 52 unsigned 32-bit expanded-key values.")
        return MalieCamelliaProfile(name=name.strip(), alignment=alignment, key=tuple(key))

    key_hex = data.get("key")
    rotate_key = data.get("rotate_key")
    if not isinstance(key_hex, str) or len(key_hex) != 64:
        raise ValueError("A CFI profile requires a 64-character hexadecimal key (32 bytes).")
    try:
        key_bytes = bytes.fromhex(key_hex)
    except ValueError as exc:
        raise ValueError("The CFI profile key is not valid hexadecimal.") from exc
    if len(key_bytes) != 32:
        raise ValueError("A CFI profile key must be exactly 32 bytes.")
    if (
        not isinstance(rotate_key, list) or len(rotate_key) != 4
        or any(isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF for value in rotate_key)
    ):
        raise ValueError("A CFI profile requires four unsigned 32-bit rotation-key values.")
    return MalieCfiProfile(
        name=name.strip(), alignment=alignment,
        key=key_bytes, rotate_key=tuple(rotate_key),
    )


def _folder_profile(root: Path) -> MalieCamelliaProfile | MalieCfiProfile | None:
    wanted = root.name.casefold()
    for profile in known_profiles():
        if profile.name.casefold() == wanted:
            return profile
    return None


def profile_for_game(root: Path) -> MalieCamelliaProfile | MalieCfiProfile | None:
    """The single best-guess profile for a game folder (custom file, then folder name)."""
    resolved = root.expanduser().resolve()
    custom = _load_custom_profile(resolved)
    if custom is not None:
        return custom
    return _folder_profile(resolved)


def candidate_profiles(root: Path) -> list[MalieCamelliaProfile | MalieCfiProfile]:
    """Profiles to try for a game folder, most likely first, without duplicates.

    Order: a local ``kotobridge-malie-profile.json``, the profile named like the folder,
    then every other title scheme GARbro knows.  Detection never trusts the folder name
    alone; see ``malie_cipher.detect_profile``.
    """
    resolved = root.expanduser().resolve()
    ordered: list[MalieCamelliaProfile | MalieCfiProfile] = []
    preferred = profile_for_game(resolved)
    if preferred is not None:
        ordered.append(preferred)
    for profile in known_profiles():
        if profile not in ordered:
            ordered.append(profile)
    return ordered


def _rol32(value: int, shift: int) -> int:
    return ((value << shift) | (value >> (32 - shift))) & _MASK32


def _ror32(value: int, shift: int) -> int:
    return ((value >> shift) | (value << (32 - shift))) & _MASK32


def _mutate_word(value: int) -> int:
    return (_rol32(value, 8) & 0x00FF00FF) | (_ror32(value, 8) & 0xFF00FF00)


def _build_sboxes():
    if len(_CAMELLIA_SBOX1) != 256:
        raise RuntimeError("Invalid Camellia S-box table.")
    s1 = _CAMELLIA_SBOX1
    # The Malie lookup tables rotate individual S-box bytes, not 32-bit words.
    # A 32-bit rotate followed by masking loses the carry bit from bit 7 and
    # produces plausible but incorrect tables (round-trip tests alone miss it).
    s2 = bytes(((value << 1) | (value >> 7)) & 0xFF for value in s1)
    s3 = bytes(((value << 7) | (value >> 1)) & 0xFF for value in s1)
    # S4 indexes S1 with a byte *rotation* (rol8(x, 1)), not a plain shift: a shift
    # drops the carry bit and corrupts every entry from 0x80 upwards. GARbro's
    # SBOX4_4404 table confirms the rotate (checked in tests/test_malie_camellia_reference.py).
    s4 = bytes(s1[((index << 1) | (index >> 7)) & 0xFF] for index in range(256))
    # Camellia's four byte-spread lookup tables, in the layout used by Malie.
    t1 = tuple(value * 0x01010100 for value in s1)
    t2 = tuple(value * 0x00010101 for value in s2)
    t3 = tuple(value * 0x01000101 for value in s3)
    t4 = tuple(value * 0x01010001 for value in s4)
    return t1, t2, t3, t4


_T1, _T2, _T3, _T4 = _build_sboxes()


def decrypt_block(block: bytes | bytearray, offset: int, profile: MalieCamelliaProfile) -> bytes:
    """Decrypt one position-dependent 16-byte Malie Camellia block."""
    if len(block) != _BLOCK_SIZE:
        raise ValueError("Camellia block must be exactly 16 bytes.")
    if len(profile.key) != 52:
        raise ValueError("Malie Camellia profile must contain 52 expanded key words.")

    d = list(struct.unpack("<4I", block))
    roll = ((offset >> 4) & 0x0F) + 16
    d = [_rol32(d[0], roll), _ror32(d[1], roll), _rol32(d[2], roll), _ror32(d[3], roll)]
    d = [_mutate_word(value) for value in d]
    key = profile.key

    d[0] ^= key[0]
    d[1] ^= key[1]
    d[2] ^= key[2]
    d[3] ^= key[3]
    k = 4

    for outer in range(3):
        for _inner in range(3):
            temp = key[k + 2] ^ d[0]
            u = _T3[(temp >> 8) & 0xFF] ^ _T4[temp & 0xFF] ^ _T2[(temp >> 16) & 0xFF] ^ _T1[temp >> 24]

            temp = key[k + 3] ^ d[1]
            v = _T4[(temp >> 8) & 0xFF] ^ _T1[temp & 0xFF] ^ _T3[(temp >> 16) & 0xFF] ^ _T2[temp >> 24]

            d[2] ^= u ^ v
            d[3] ^= u ^ v ^ _ror32(u, 8)

            temp = key[k] ^ d[2]
            u = _T3[(temp >> 8) & 0xFF] ^ _T4[temp & 0xFF] ^ _T2[(temp >> 16) & 0xFF] ^ _T1[temp >> 24]

            temp = key[k + 1] ^ d[3]
            v = _T4[(temp >> 8) & 0xFF] ^ _T1[temp & 0xFF] ^ _T3[(temp >> 16) & 0xFF] ^ _T2[temp >> 24]

            d[0] ^= u ^ v
            d[1] ^= u ^ v ^ _ror32(u, 8)
            k += 4

        if outer < 2:
            d[1] ^= _rol32(d[0] & key[k + 2], 1)
            d[0] ^= d[1] | key[k + 3]
            d[2] ^= d[3] | key[k + 1]
            d[3] ^= _rol32(d[2] & key[k], 1)
            k += 4

    d[0], d[2] = d[2], d[0]
    d[1], d[3] = d[3], d[1]
    d[0] ^= key[k]
    d[1] ^= key[k + 1]
    d[2] ^= key[k + 2]
    d[3] ^= key[k + 3]

    # The final word mutation converts the block back to its byte-stream representation.
    d = [_mutate_word(value) for value in d]
    return struct.pack("<4I", *d)


def encrypt_block(block: bytes | bytearray, offset: int, profile: MalieCamelliaProfile) -> bytes:
    """Encrypt one position-dependent 16-byte Malie Camellia block."""
    if len(block) != _BLOCK_SIZE:
        raise ValueError("Camellia block must be exactly 16 bytes.")
    if len(profile.key) != 52:
        raise ValueError("Malie Camellia profile must contain 52 expanded key words.")

    d = [_mutate_word(value) for value in struct.unpack("<4I", block)]
    key = profile.key
    k = 51

    d[0] ^= key[k - 3]
    d[1] ^= key[k - 2]
    d[2] ^= key[k - 1]
    d[3] ^= key[k]
    k -= 4

    for outer in range(3):
        for _inner in range(3):
            temp = key[k - 3] ^ d[0]
            u = _T3[(temp >> 8) & 0xFF] ^ _T4[temp & 0xFF] ^ _T2[(temp >> 16) & 0xFF] ^ _T1[temp >> 24]

            temp = key[k - 2] ^ d[1]
            v = _T4[(temp >> 8) & 0xFF] ^ _T1[temp & 0xFF] ^ _T3[(temp >> 16) & 0xFF] ^ _T2[temp >> 24]

            d[2] ^= u ^ v
            d[3] ^= u ^ v ^ _ror32(u, 8)

            temp = key[k - 1] ^ d[2]
            u = _T3[(temp >> 8) & 0xFF] ^ _T4[temp & 0xFF] ^ _T2[(temp >> 16) & 0xFF] ^ _T1[temp >> 24]

            temp = key[k] ^ d[3]
            v = _T4[(temp >> 8) & 0xFF] ^ _T1[temp & 0xFF] ^ _T3[(temp >> 16) & 0xFF] ^ _T2[temp >> 24]

            d[0] ^= u ^ v
            d[1] ^= u ^ v ^ _ror32(u, 8)
            k -= 4

        if outer < 2:
            d[1] ^= _rol32(d[0] & key[k - 3], 1)
            d[0] ^= d[1] | key[k - 2]
            d[2] ^= d[3] | key[k]
            d[3] ^= _rol32(d[2] & key[k - 1], 1)
            k -= 4

    d[0], d[2] = d[2], d[0]
    d[1], d[3] = d[3], d[1]
    d[0] ^= key[k - 3]
    d[1] ^= key[k - 2]
    d[2] ^= key[k - 1]
    d[3] ^= key[k]
    d = [_mutate_word(value) for value in d]

    roll = ((offset >> 4) & 0x0F) + 16
    d = [_ror32(d[0], roll), _rol32(d[1], roll), _ror32(d[2], roll), _rol32(d[3], roll)]
    return struct.pack("<4I", *d)


def transform_file(source: Path, destination: Path, profile: MalieCamelliaProfile, *, decrypt: bool) -> None:
    """Transform a complete aligned archive using bounded memory."""
    source = source.expanduser().resolve()
    destination = destination.expanduser().resolve()
    size = source.stat().st_size
    if size == 0 or size % _BLOCK_SIZE:
        raise ValueError("Encrypted Malie archive size must be a non-zero multiple of 16 bytes.")

    worker = decrypt_block if decrypt else encrypt_block
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as input_stream, destination.open("xb") as output_stream:
        offset = 0
        while offset < size:
            chunk = input_stream.read(1024 * 1024)
            if not chunk:
                raise OSError("Unexpected end of Malie archive while transforming.")
            if len(chunk) % _BLOCK_SIZE:
                raise ValueError("A Malie transform chunk was not 16-byte aligned.")
            transformed = bytearray(len(chunk))
            for index in range(0, len(chunk), _BLOCK_SIZE):
                transformed[index:index + _BLOCK_SIZE] = worker(
                    chunk[index:index + _BLOCK_SIZE], offset + index, profile
                )
            output_stream.write(transformed)
            offset += len(chunk)
        output_stream.flush()
        os.fsync(output_stream.fileno())
