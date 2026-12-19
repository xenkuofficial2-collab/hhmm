"""Find a Malie Camellia key by scanning a memory dump, a file, or a running game.

Malie games decrypt their archives with a pre-expanded 52-word Camellia key that sits in
the game's memory while it runs.  The expanded key has fixed word-level repeats (they come
from the key schedule's rotations), so a cheap vectorised filter finds the few places in a
memory image that look like a key.  Every candidate is then *proven* by decrypting the
header block of the user's own archives and checking for a LIBP/LIBU signature, so a key
is never guessed or accepted on structure alone.  Nothing in the game folder is modified.
"""
from __future__ import annotations

import csv
import ctypes
import io
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator

import numpy as np

from kotobridge.engines.malie_archive import EncryptedMalieArchive, MalieArchiveError
from kotobridge.engines.malie_camellia import MalieCamelliaProfile, decrypt_block
from kotobridge.engines.malie_libu import EncryptedMalieLibUArchive

KEY_WORDS = 52
PROFILE_FILE = "kotobridge-malie-profile.json"
# (index, index it must equal): word-aligned rotation repeats of the Camellia-128 schedule.
_RELATIONS = (
    (28, 19), (29, 16), (30, 17), (31, 18),
    (32, 10), (33, 11), (34, 8), (35, 9),
    (36, 1), (37, 2), (38, 3), (39, 0),
)
_ALIGNMENTS = (4096, 2048, 1024, 8192, 16384, 32768, 65536)
_MAX_CANDIDATES_PER_BUFFER = 4000

Progress = Callable[[int, int, str], None]
Cancelled = Callable[[], bool]


class KeyFinderError(RuntimeError):
    pass


@dataclass(slots=True)
class KeyFinderResult:
    profile: MalieCamelliaProfile
    matched_archives: list[str]
    verified_archives: list[str]
    source: str
    candidates_checked: int = 0
    notes: list[str] = field(default_factory=list)


def candidate_keys(buffer: bytes | bytearray | memoryview, alignments: Iterable[int] = (0,)) -> Iterator[tuple[int, tuple[int, ...]]]:
    """Yield (byte offset, 52 words) for every window with the Camellia-128 schedule structure."""
    view = memoryview(buffer)
    for shift in alignments:
        part = view[shift:]
        words = len(part) // 4
        if words < KEY_WORDS:
            continue
        w = np.frombuffer(part, dtype="<u4", count=words)
        n = words - KEY_WORDS + 1
        mask = w[0:n] != 0
        for a, b in _RELATIONS:
            mask &= w[a:a + n] == w[b:b + n]
        hits = np.nonzero(mask)[0][:_MAX_CANDIDATES_PER_BUFFER]
        for index in hits:
            key = tuple(int(x) for x in w[index:index + KEY_WORDS])
            if len(set(key)) >= 24:  # rejects padding, fill patterns and repeated tables
                yield shift + int(index) * 4, key


def _read_header(path: Path) -> bytes | None:
    try:
        with path.open("rb") as stream:
            data = stream.read(16)
    except OSError:
        return None
    return data if len(data) == 16 else None


def header_matches(key: tuple[int, ...], headers: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    profile = MalieCamelliaProfile(name="candidate", alignment=4096, key=key)
    found = []
    for name, header in headers:
        plain = decrypt_block(header, 0, profile)
        if plain[:4] in (b"LIBP", b"LIBU"):
            found.append((name, plain[:4]))
    return found


def _try_open(path: Path, signature: bytes, profile: MalieCamelliaProfile) -> bool:
    opener = EncryptedMalieArchive.open if signature == b"LIBP" else EncryptedMalieLibUArchive.open
    try:
        opener(path, profile)
        return True
    except (MalieArchiveError, ValueError, OSError):
        return False


def verify_key(
    key: tuple[int, ...], archives: dict[str, Path], matches: list[tuple[str, bytes]]
) -> tuple[MalieCamelliaProfile, list[str]]:
    """Pick the archive alignment that fully opens the matched archives (index validated)."""
    for alignment in _ALIGNMENTS:
        profile = MalieCamelliaProfile(name="Recovered key", alignment=alignment, key=key)
        ok = [name for name, sig in matches if _try_open(archives[name], sig, profile)]
        if ok:
            return profile, ok
    return MalieCamelliaProfile(name="Recovered key", alignment=4096, key=key), []


def _scan_file_chunks(path: Path, chunk: int, progress: Progress | None, cancelled: Cancelled | None):
    size = path.stat().st_size
    overlap = KEY_WORDS * 4 + 4
    done = 0
    with path.open("rb") as stream:
        while done < size:
            if cancelled and cancelled():
                raise KeyFinderError("Cancelled.")
            stream.seek(max(0, done - overlap))
            data = stream.read(chunk + overlap)
            if not data:
                break
            yield data, (0, 1, 2, 3)
            done += chunk
            if progress:
                progress(min(done, size), size, f"Scanning {path.name}")


if sys.platform == "win32":
    from ctypes import wintypes

    class _MBI(ctypes.Structure):
        _fields_ = [
            ("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
            ("AllocationProtect", wintypes.DWORD), ("PartitionId", wintypes.WORD),
            ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD),
            ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD),
        ]


def list_processes() -> list[tuple[str, int]]:
    """Running processes as (name, pid). Windows only; empty elsewhere."""
    if sys.platform != "win32":
        return []
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for row in csv.reader(io.StringIO(out)):
        if len(row) >= 2 and row[1].isdigit():
            found.append((row[0], int(row[1])))
    return found


def _process_chunks(pid: int, progress: Progress | None, cancelled: Cancelled | None):
    if sys.platform != "win32":
        raise KeyFinderError("Scanning a running game is only available on Windows.")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_MBI), ctypes.c_size_t]
    k32.VirtualQueryEx.restype = ctypes.c_size_t
    k32.ReadProcessMemory.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
    ]
    k32.ReadProcessMemory.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.OpenProcess(0x0400 | 0x0010, False, pid)  # QUERY_INFORMATION | VM_READ
    if not handle:
        raise KeyFinderError(
            "Could not open the game process. Start the game normally (not as administrator), "
            "or run KotoBridge with the same privileges as the game."
        )
    try:
        address, limit, scanned = 0, 0x7FFFFFFF0000, 0
        mbi = _MBI()
        piece, overlap = 32 << 20, KEY_WORDS * 4 + 4
        while address < limit:
            if cancelled and cancelled():
                raise KeyFinderError("Cancelled.")
            if not k32.VirtualQueryEx(handle, ctypes.c_void_p(address), ctypes.byref(mbi), ctypes.sizeof(mbi)):
                break
            base, size = int(mbi.BaseAddress or 0), int(mbi.RegionSize)
            address = base + size
            if mbi.State != 0x1000 or mbi.Protect & 0x101 or mbi.Protect == 0:  # not committed / guard / no access
                continue
            offset = 0
            while offset < size:
                length = min(piece, size - offset)
                buf = (ctypes.c_ubyte * length)()
                got = ctypes.c_size_t(0)
                if k32.ReadProcessMemory(handle, ctypes.c_void_p(base + offset), buf, length, ctypes.byref(got)) and got.value:
                    yield bytes(buf[:got.value]), (0,)
                scanned += length
                if offset + length >= size:
                    break
                offset += length - overlap
            if progress:
                progress(scanned, scanned + 1, "Scanning game memory")
    finally:
        k32.CloseHandle(handle)


def find_malie_key(
    archive_paths: Iterable[Path], *, dump: Path | None = None, pid: int | None = None,
    progress: Progress | None = None, cancelled: Cancelled | None = None, chunk_size: int = 64 << 20,
) -> KeyFinderResult | None:
    """Return a verified key for the given archives, or None if the source does not contain it."""
    archives: dict[str, Path] = {}
    headers: list[tuple[str, bytes]] = []
    for path in archive_paths:
        header = _read_header(Path(path))
        if header is not None:
            archives[Path(path).name] = Path(path)
            headers.append((Path(path).name, header))
    if not headers:
        raise KeyFinderError("None of the archive files could be read.")
    if (dump is None) == (pid is None):
        raise KeyFinderError("Choose exactly one source: a memory dump file or a running game.")

    chunks = _scan_file_chunks(Path(dump), chunk_size, progress, cancelled) if dump else _process_chunks(pid, progress, cancelled)
    seen: set[tuple[int, ...]] = set()
    checked = 0
    for data, alignments in chunks:
        for _offset, key in candidate_keys(data, alignments):
            if key in seen:
                continue
            seen.add(key)
            checked += 1
            matches = header_matches(key, headers)
            if matches:
                profile, verified = verify_key(key, archives, matches)
                return KeyFinderResult(
                    profile=profile, matched_archives=[n for n, _ in matches], verified_archives=verified,
                    source=str(dump) if dump else f"process {pid}", candidates_checked=checked,
                )
    return None


def write_profile(game_root: Path, result: KeyFinderResult, name: str | None = None) -> Path:
    """Save the recovered key as kotobridge-malie-profile.json in the game folder (atomic)."""
    root = Path(game_root).resolve()
    target = root / PROFILE_FILE
    if target.is_symlink():
        raise KeyFinderError("Refusing to overwrite a symlinked profile file.")
    data = {
        "name": (name or root.name or "Recovered key")[:100],
        "algorithm": "camellia",
        "alignment": result.profile.alignment,
        "key": list(result.profile.key),
    }
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".kb-profile-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return target
