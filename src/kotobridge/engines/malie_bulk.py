"""Vectorised Malie block ciphers.

The per-block reference implementations in ``malie_camellia`` / ``malie_cfi`` run at
under 1 MB/s in pure Python, which made large EXEC files (and the raw-EXEC probe) take
minutes. These routines apply the *same* maths to whole buffers with NumPy and are
checked against the reference blocks in ``tests/test_malie_bulk.py``.

Every public function takes a 16-byte-aligned ``start_offset`` (the absolute archive
offset of ``data[0]``) and a buffer whose length is a multiple of 16.
"""
from __future__ import annotations

import numpy as np

from kotobridge.engines import malie_camellia as _cam
from kotobridge.engines.malie_camellia import MalieCamelliaProfile
from kotobridge.engines.malie_cfi import MalieCfiProfile

_CHUNK_BLOCKS = 1 << 18  # 4 MiB per pass keeps temporary arrays small.

_T1 = np.array(_cam._T1, dtype=np.uint32)
_T2 = np.array(_cam._T2, dtype=np.uint32)
_T3 = np.array(_cam._T3, dtype=np.uint32)
_T4 = np.array(_cam._T4, dtype=np.uint32)
_U32 = np.uint32


def _rol(x: np.ndarray, n) -> np.ndarray:
    n = np.asarray(n, dtype=np.uint32) & _U32(31)
    return (x << n) | (x >> ((_U32(32) - n) & _U32(31)))


def _ror(x: np.ndarray, n) -> np.ndarray:
    n = np.asarray(n, dtype=np.uint32) & _U32(31)
    return (x >> n) | (x << ((_U32(32) - n) & _U32(31)))


def _check(data, start_offset: int) -> None:
    if start_offset < 0 or start_offset & 0xF:
        raise ValueError("Malie bulk cipher needs a 16-byte-aligned start offset.")
    if len(data) & 0xF:
        raise ValueError("Malie bulk cipher needs a buffer whose size is a multiple of 16.")


def _u(temp):  # U lookup (matches reference: T3[>>8], T4[&FF], T2[>>16], T1[>>24])
    return _T3[(temp >> _U32(8)) & _U32(0xFF)] ^ _T4[temp & _U32(0xFF)] ^ _T2[(temp >> _U32(16)) & _U32(0xFF)] ^ _T1[temp >> _U32(24)]


def _v(temp):  # V lookup (T4[>>8], T1[&FF], T3[>>16], T2[>>24])
    return _T4[(temp >> _U32(8)) & _U32(0xFF)] ^ _T1[temp & _U32(0xFF)] ^ _T3[(temp >> _U32(16)) & _U32(0xFF)] ^ _T2[temp >> _U32(24)]


def _camellia_decrypt(words: np.ndarray, first_block: int, key: tuple[int, ...]) -> np.ndarray:
    n = words.shape[0]
    roll = ((np.arange(n, dtype=np.uint64) + np.uint64(first_block)) & np.uint64(0x0F)).astype(np.uint32) + _U32(16)
    d0 = _rol(words[:, 0], roll).byteswap()
    d1 = _ror(words[:, 1], roll).byteswap()
    d2 = _rol(words[:, 2], roll).byteswap()
    d3 = _ror(words[:, 3], roll).byteswap()
    k = [_U32(v) for v in key]
    d0 = d0 ^ k[0]; d1 = d1 ^ k[1]; d2 = d2 ^ k[2]; d3 = d3 ^ k[3]
    p = 4
    for outer in range(3):
        for _ in range(3):
            u = _u(k[p + 2] ^ d0)
            v = _v(k[p + 3] ^ d1)
            d2 = d2 ^ u ^ v
            d3 = d3 ^ u ^ v ^ _ror(u, 8)
            u = _u(k[p] ^ d2)
            v = _v(k[p + 1] ^ d3)
            d0 = d0 ^ u ^ v
            d1 = d1 ^ u ^ v ^ _ror(u, 8)
            p += 4
        if outer < 2:
            d1 = d1 ^ _rol(d0 & k[p + 2], 1)
            d0 = d0 ^ (d1 | k[p + 3])
            d2 = d2 ^ (d3 | k[p + 1])
            d3 = d3 ^ _rol(d2 & k[p], 1)
            p += 4
    d0, d2 = d2, d0
    d1, d3 = d3, d1
    out = np.empty_like(words)
    out[:, 0] = (d0 ^ k[p]).byteswap()
    out[:, 1] = (d1 ^ k[p + 1]).byteswap()
    out[:, 2] = (d2 ^ k[p + 2]).byteswap()
    out[:, 3] = (d3 ^ k[p + 3]).byteswap()
    return out


def _camellia_encrypt(words: np.ndarray, first_block: int, key: tuple[int, ...]) -> np.ndarray:
    n = words.shape[0]
    roll = ((np.arange(n, dtype=np.uint64) + np.uint64(first_block)) & np.uint64(0x0F)).astype(np.uint32) + _U32(16)
    k = [_U32(v) for v in key]
    d0 = words[:, 0].byteswap() ^ k[48]
    d1 = words[:, 1].byteswap() ^ k[49]
    d2 = words[:, 2].byteswap() ^ k[50]
    d3 = words[:, 3].byteswap() ^ k[51]
    p = 47
    for outer in range(3):
        for _ in range(3):
            u = _u(k[p - 3] ^ d0)
            v = _v(k[p - 2] ^ d1)
            d2 = d2 ^ u ^ v
            d3 = d3 ^ u ^ v ^ _ror(u, 8)
            u = _u(k[p - 1] ^ d2)
            v = _v(k[p] ^ d3)
            d0 = d0 ^ u ^ v
            d1 = d1 ^ u ^ v ^ _ror(u, 8)
            p -= 4
        if outer < 2:
            d1 = d1 ^ _rol(d0 & k[p - 3], 1)
            d0 = d0 ^ (d1 | k[p - 2])
            d2 = d2 ^ (d3 | k[p])
            d3 = d3 ^ _rol(d2 & k[p - 1], 1)
            p -= 4
    d0, d2 = d2, d0
    d1, d3 = d3, d1
    d0 = (d0 ^ k[p - 3]).byteswap()
    d1 = (d1 ^ k[p - 2]).byteswap()
    d2 = (d2 ^ k[p - 1]).byteswap()
    d3 = (d3 ^ k[p]).byteswap()
    out = np.empty_like(words)
    out[:, 0] = _ror(d0, roll)
    out[:, 1] = _rol(d1, roll)
    out[:, 2] = _ror(d2, roll)
    out[:, 3] = _rol(d3, roll)
    return out


def _cfi_indexes(first_block: int, n: int, key: bytes):
    key_arr = np.frombuffer(key, dtype=np.uint8).astype(np.uint32) ^ _U32(0xA5)
    bi = (np.arange(n, dtype=np.uint64) + np.uint64(first_block)) & np.uint64(0xFFFFFFFF)

    def shift(add: int) -> np.ndarray:
        return key_arr[((bi + np.uint64(add & 0xFFFFFFFF)) & np.uint64(0x1F)).astype(np.intp)]

    return shift


def _cfi_decrypt(raw: np.ndarray, first_block: int, profile: MalieCfiProfile) -> np.ndarray:
    n = raw.shape[0]
    raw = raw.copy()
    raw[:, 1:] ^= raw[:, :1]  # aligned blocks: byte 0 is the whitespace key byte
    words = raw.view("<u4").reshape(n, 4).astype(np.uint32)
    shift = _cfi_indexes(first_block, n, profile.key)
    rk = [np.full(n, v, dtype=np.uint32) for v in profile.rotate_key]
    k = _ror(rk[0], shift(0));   words[:, 0] = _ror(words[:, 0] ^ k, shift(12))
    k = _rol(rk[1], shift(3));   words[:, 1] = _rol(words[:, 1] ^ k, shift(15))
    k = _ror(rk[2], shift(6));   words[:, 2] = _ror(words[:, 2] ^ k, shift(-14))
    k = _rol(rk[3], shift(9));   words[:, 3] = _rol(words[:, 3] ^ k, shift(-11))
    return words


def _cfi_encrypt(words: np.ndarray, first_block: int, profile: MalieCfiProfile) -> np.ndarray:
    n = words.shape[0]
    words = words.copy()
    shift = _cfi_indexes(first_block, n, profile.key)
    rk = [np.full(n, v, dtype=np.uint32) for v in profile.rotate_key]
    k = _ror(rk[0], shift(0));   words[:, 0] = _rol(words[:, 0], shift(12)) ^ k
    k = _rol(rk[1], shift(3));   words[:, 1] = _ror(words[:, 1], shift(15)) ^ k
    k = _ror(rk[2], shift(6));   words[:, 2] = _rol(words[:, 2], shift(-14)) ^ k
    k = _rol(rk[3], shift(9));   words[:, 3] = _ror(words[:, 3], shift(-11)) ^ k
    raw = np.ascontiguousarray(words).view(np.uint8).reshape(n, 16).copy()
    raw[:, 1:] ^= raw[:, :1]
    return raw


def _run(data, start_offset: int, profile, decrypt: bool) -> bytes:
    _check(data, start_offset)
    total_blocks = len(data) // 16
    if total_blocks == 0:
        return b""
    out = bytearray(len(data))
    view = memoryview(data)
    for first in range(0, total_blocks, _CHUNK_BLOCKS):
        count = min(_CHUNK_BLOCKS, total_blocks - first)
        chunk = np.frombuffer(view[first * 16:(first + count) * 16], dtype="<u4").reshape(count, 4).astype(np.uint32)
        block_no = (start_offset >> 4) + first
        if isinstance(profile, MalieCamelliaProfile):
            if len(profile.key) != 52:
                raise ValueError("Malie Camellia profile must contain 52 expanded key words.")
            result = (_camellia_decrypt if decrypt else _camellia_encrypt)(chunk, block_no, profile.key)
            payload = np.ascontiguousarray(result.astype("<u4")).tobytes()
        elif isinstance(profile, MalieCfiProfile):
            if decrypt:
                raw = np.frombuffer(view[first * 16:(first + count) * 16], dtype=np.uint8).reshape(count, 16)
                result = _cfi_decrypt(raw, block_no, profile)
                payload = np.ascontiguousarray(result.astype("<u4")).tobytes()
            else:
                result = _cfi_encrypt(chunk, block_no, profile)
                payload = result.tobytes()
        else:
            raise TypeError(f"Unsupported Malie cipher profile type: {type(profile).__name__}")
        out[first * 16:(first + count) * 16] = payload
    return bytes(out)


def decrypt_range(data: bytes | bytearray | memoryview, start_offset: int, profile) -> bytes:
    """Decrypt ``data`` that sits at absolute ``start_offset`` (16-aligned) in the archive."""
    return _run(data, start_offset, profile, True)


def encrypt_range(data: bytes | bytearray | memoryview, start_offset: int, profile) -> bytes:
    """Encrypt clear ``data`` destined for absolute ``start_offset`` (16-aligned)."""
    return _run(data, start_offset, profile, False)
