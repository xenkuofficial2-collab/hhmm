from __future__ import annotations

import struct
from dataclasses import dataclass


_MASK32 = 0xFFFFFFFF


@dataclass(frozen=True, slots=True)
class MalieCfiProfile:
    """A title-specific Malie CFI profile; key material is supplied per game."""

    name: str
    alignment: int
    key: bytes
    rotate_key: tuple[int, int, int, int]


def _rol32(value: int, shift: int) -> int:
    shift &= 31
    if shift == 0:
        return value & _MASK32
    return ((value << shift) | (value >> (32 - shift))) & _MASK32


def _ror32(value: int, shift: int) -> int:
    shift &= 31
    if shift == 0:
        return value & _MASK32
    return ((value >> shift) | (value << (32 - shift))) & _MASK32


def _validate(block: bytes | bytearray, profile: MalieCfiProfile) -> None:
    if len(block) != 16:
        raise ValueError("Malie CFI blocks must be exactly 16 bytes.")
    if len(profile.key) != 32 or len(profile.rotate_key) != 4:
        raise ValueError("Malie CFI profile requires a 32-byte key and four rotation-key words.")
    if any(value < 0 or value > _MASK32 for value in profile.rotate_key):
        raise ValueError("Malie CFI rotation-key values must be unsigned 32-bit integers.")


def decrypt_block(block: bytes | bytearray, offset: int, profile: MalieCfiProfile) -> bytes:
    """Decrypt one position-dependent Malie CFI block."""
    _validate(block, profile)
    raw = bytearray(block)
    byte_index = offset & 0x0F
    first = raw[byte_index]
    for index in range(16):
        if index != byte_index:
            raw[index] ^= first

    block_index = (offset & 0xFFFFFFFF) >> 4
    d0, d1, d2, d3 = struct.unpack("<4I", raw)
    key = profile.key
    rotate = profile.rotate_key

    k = _ror32(rotate[0], key[block_index & 0x1F] ^ 0xA5)
    d0 = _ror32(d0 ^ k, key[(block_index + 12) & 0x1F] ^ 0xA5)
    k = _rol32(rotate[1], key[(block_index + 3) & 0x1F] ^ 0xA5)
    d1 = _rol32(d1 ^ k, key[(block_index + 15) & 0x1F] ^ 0xA5)
    k = _ror32(rotate[2], key[(block_index + 6) & 0x1F] ^ 0xA5)
    d2 = _ror32(d2 ^ k, key[(block_index - 14) & 0x1F] ^ 0xA5)
    k = _rol32(rotate[3], key[(block_index + 9) & 0x1F] ^ 0xA5)
    d3 = _rol32(d3 ^ k, key[(block_index - 11) & 0x1F] ^ 0xA5)
    return struct.pack("<4I", d0, d1, d2, d3)


def encrypt_block(block: bytes | bytearray, offset: int, profile: MalieCfiProfile) -> bytes:
    """Encrypt one position-dependent Malie CFI block (inverse of decrypt_block)."""
    _validate(block, profile)
    block_index = (offset & 0xFFFFFFFF) >> 4
    d0, d1, d2, d3 = struct.unpack("<4I", block)
    key = profile.key
    rotate = profile.rotate_key

    k = _ror32(rotate[0], key[block_index & 0x1F] ^ 0xA5)
    d0 = _rol32(d0, key[(block_index + 12) & 0x1F] ^ 0xA5) ^ k
    k = _rol32(rotate[1], key[(block_index + 3) & 0x1F] ^ 0xA5)
    d1 = _ror32(d1, key[(block_index + 15) & 0x1F] ^ 0xA5) ^ k
    k = _ror32(rotate[2], key[(block_index + 6) & 0x1F] ^ 0xA5)
    d2 = _rol32(d2, key[(block_index - 14) & 0x1F] ^ 0xA5) ^ k
    k = _rol32(rotate[3], key[(block_index + 9) & 0x1F] ^ 0xA5)
    d3 = _ror32(d3, key[(block_index - 11) & 0x1F] ^ 0xA5) ^ k

    raw = bytearray(struct.pack("<4I", d0, d1, d2, d3))
    byte_index = offset & 0x0F
    first = raw[byte_index]
    for index in range(16):
        if index != byte_index:
            raw[index] ^= first
    return bytes(raw)
