"""Read and rewrite the player-visible text stored in a Windows executable's resources.

A game engine's .exe keeps a few user-facing strings as ordinary Windows resources: message
boxes ("Are you sure you want to quit?"), the window menu (File, Quick save, Config…), and
so on. Those are not in the game's scripts, so script extraction never sees them.

Only two resource kinds are handled, and only text a player can actually meet:

* ``RT_STRING`` entries that contain real text in the source language (identifiers,
  registry paths and ``test`` placeholders are ignored because they contain no source text);
* ``RT_MENU`` entries of the menus the game shows to players (developer-tool menus are skipped).

Writing never touches the original: a copy is made and rewritten with the Windows
``UpdateResource`` API, then read back and verified before it is kept.
"""
from __future__ import annotations

import ctypes
import re
import shutil
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

from kotobridge.cleaning import skip_reason
from kotobridge.models import TranslationEntry

LOCATOR_PREFIX = "pe-text"
RT_MENU, RT_STRING = 4, 6
MF_POPUP, MF_END = 0x0010, 0x0080
# Menus used by the Malie debugger/editor tooling, not by players.
DEVELOPER_MENUS = {"APP_DEBUG", "DEBUGLOG", "DUMMY", "LAYER_CAMERA", "SCENECHECK", "SYSTEM"}


class ExeTextError(RuntimeError):
    pass


# ---------------------------------------------------------------------- string tables

def parse_string_block(data: bytes) -> list[str]:
    strings: list[str] = []
    position = 0
    for _ in range(16):
        if position + 2 > len(data):
            strings.append("")
            continue
        length = struct.unpack_from("<H", data, position)[0]
        position += 2
        end = position + 2 * length
        if end > len(data):
            raise ExeTextError("Truncated string-table block.")
        strings.append(data[position:end].decode("utf-16-le", "surrogatepass"))
        position = end
    return strings


def build_string_block(strings: list[str]) -> bytes:
    if len(strings) != 16:
        raise ExeTextError("A string-table block holds exactly 16 strings.")
    out = bytearray()
    for text in strings:
        encoded = text.encode("utf-16-le", "surrogatepass")
        out += struct.pack("<H", len(encoded) // 2) + encoded
    return bytes(out)


# ----------------------------------------------------------------------------- menus

@dataclass
class MenuItem:
    flags: int
    item_id: int | None
    text: str
    children: list["MenuItem"] = field(default_factory=list)

    @property
    def is_popup(self) -> bool:
        return bool(self.flags & MF_POPUP)


def _read_zstring(data: bytes, position: int) -> tuple[str, int]:
    end = position
    while end + 2 <= len(data) and data[end:end + 2] != b"\0\0":
        end += 2
    if end + 2 > len(data):
        raise ExeTextError("Unterminated menu string.")
    return data[position:end].decode("utf-16-le", "surrogatepass"), end + 2


def _parse_items(data: bytes, position: int) -> tuple[list[MenuItem], int]:
    items: list[MenuItem] = []
    while True:
        if position + 2 > len(data):
            raise ExeTextError("Truncated menu template.")
        flags = struct.unpack_from("<H", data, position)[0]
        position += 2
        if flags & MF_POPUP:
            text, position = _read_zstring(data, position)
            children, position = _parse_items(data, position)
            items.append(MenuItem(flags, None, text, children))
        else:
            if position + 2 > len(data):
                raise ExeTextError("Truncated menu item.")
            item_id = struct.unpack_from("<H", data, position)[0]
            position += 2
            text, position = _read_zstring(data, position)
            items.append(MenuItem(flags, item_id, text))
        if flags & MF_END:
            return items, position


def parse_menu(data: bytes) -> list[MenuItem]:
    """Parse a classic (version 0) menu template. MENUEX templates are not supported."""
    if len(data) < 4:
        raise ExeTextError("Menu template is too short.")
    version, header_size = struct.unpack_from("<HH", data, 0)
    if version != 0:
        raise ExeTextError("Extended (MENUEX) menus are not supported.")
    items, end = _parse_items(data, 4 + header_size)
    if data[end:].strip(b"\0"):
        raise ExeTextError("Unexpected data after the menu template.")
    return items


def _build_items(items: list[MenuItem]) -> bytes:
    out = bytearray()
    for index, item in enumerate(items):
        flags = (item.flags & ~MF_END) | (MF_END if index == len(items) - 1 else 0)
        out += struct.pack("<H", flags)
        if item.is_popup:
            out += item.text.encode("utf-16-le", "surrogatepass") + b"\0\0"
            out += _build_items(item.children)
        else:
            out += struct.pack("<H", item.item_id or 0)
            out += item.text.encode("utf-16-le", "surrogatepass") + b"\0\0"
    return bytes(out)


def build_menu(items: list[MenuItem]) -> bytes:
    return struct.pack("<HH", 0, 0) + _build_items(items)


def _walk(items: list[MenuItem], path: tuple[int, ...] = ()):
    for index, item in enumerate(items):
        here = path + (index,)
        if not item.is_popup and item.item_id == 0 and not item.text:
            continue  # separator
        yield here, item
        if item.is_popup:
            yield from _walk(item.children, here)


def _item_at(items: list[MenuItem], path: list[int]) -> MenuItem:
    item = items[path[0]]
    for index in path[1:]:
        item = item.children[index]
    return item


# ------------------------------------------------------- accelerators and shortcuts

_JP_ACCEL_RE = re.compile(r"^(?P<label>.*?)\(&?(?P<key>[A-Za-z0-9])\)(?P<tail>(?:\.\.\.|\u2026)?)$", re.DOTALL)


def split_menu_text(text: str) -> tuple[str, str, str]:
    """Split a menu caption into ``(label, accelerator key, untouched suffix)``.

    ``'クイックセーブ\\tF9'`` → ``('クイックセーブ', '', '\\tF9')`` and
    ``'コンフィグ(&C)...'`` → ``('コンフィグ', 'C', '...')``. The suffix (shortcut key text and
    trailing ellipsis) is never translated.
    """
    shortcut = ""
    if "\t" in text:
        text, rest = text.split("\t", 1)
        shortcut = "\t" + rest
    accelerator, tail = "", ""
    match = _JP_ACCEL_RE.match(text)
    if match and ("&" in text or len(match.group("label")) > 0):
        accelerator, text, tail = match.group("key"), match.group("label").rstrip(), match.group("tail")
    elif "&" in text:
        index = text.index("&")
        if index + 1 < len(text):
            accelerator = text[index + 1]
        text = text.replace("&", "", 1)
    return text, accelerator, tail + shortcut


def join_menu_text(label: str, accelerator: str, suffix: str) -> str:
    label = label.replace("&", "&&").strip()
    if accelerator and label:
        spot = label.lower().find(accelerator.lower())
        if spot < 0 or not label[spot].isalnum():
            spot = next((i for i, ch in enumerate(label) if ch.isalnum()), -1)
        if spot >= 0:
            label = label[:spot] + "&" + label[spot:]
    return label + suffix


# ------------------------------------------------------------------------- reading

def _resources(pe):
    """Yield ``(type_id, name, language, data_bytes)`` for every resource leaf."""
    root = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
    if root is None:
        return
    for type_entry in root.entries:
        if type_entry.id is None or not hasattr(type_entry, "directory"):
            continue
        for name_entry in type_entry.directory.entries:
            name = name_entry.id if name_entry.id is not None else (name_entry.name.decode("utf-8", "replace")
                                                                    if isinstance(name_entry.name, bytes) else str(name_entry.name))
            if not hasattr(name_entry, "directory"):
                continue
            for lang_entry in name_entry.directory.entries:
                data = lang_entry.data.struct
                yield type_entry.id, name, lang_entry.id, pe.get_data(data.OffsetToData, data.Size)


def extract_exe_text(exe: Path, relative_name: str, source_language: str = "JA") -> list[TranslationEntry]:
    try:
        import pefile
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ExeTextError("The 'pefile' package is required to read executable resources.") from exc
    try:
        pe = pefile.PE(str(exe), fast_load=False)
    except pefile.PEFormatError as exc:
        raise ExeTextError(f"{exe.name} is not a readable Windows executable: {exc}") from exc
    entries: list[TranslationEntry] = []
    try:
        for type_id, name, lang, data in _resources(pe):
            if type_id == RT_STRING and isinstance(name, int):
                for index, text in enumerate(parse_string_block(data)):
                    if text and skip_reason(text, source_language) is None:
                        locator = [LOCATOR_PREFIX, relative_name, "string", name, lang, index]
                        entries.append(TranslationEntry.build(
                            text, relative_name, locator, f"Engine message #{(name - 1) * 16 + index}"))
            elif type_id == RT_MENU and str(name).upper() not in DEVELOPER_MENUS:
                try:
                    items = parse_menu(data)
                except ExeTextError:
                    continue
                for path, item in _walk(items):
                    label, _accelerator, _shortcut = split_menu_text(item.text)
                    if label and skip_reason(label, source_language) is None:
                        locator = [LOCATOR_PREFIX, relative_name, "menu", name, lang, list(path)]
                        entries.append(TranslationEntry.build(
                            label, relative_name, locator, f"Engine menu {name}"))
    finally:
        pe.close()
    return entries


def is_exe_entry(entry: TranslationEntry) -> bool:
    return bool(entry.locator) and entry.locator[0] == LOCATOR_PREFIX


# ------------------------------------------------------------------------- writing

def _plan_updates(exe: Path, entries: list[TranslationEntry]) -> dict[tuple[int, object, int], bytes]:
    import pefile

    wanted: dict[tuple, str] = {}
    for entry in entries:
        if not is_exe_entry(entry) or not entry.target.strip() or entry.target == entry.source:
            continue
        wanted[tuple(map(lambda x: tuple(x) if isinstance(x, list) else x, entry.locator[2:]))] = entry.target.strip()
    if not wanted:
        raise ExeTextError("There are no translated engine strings to write.")

    pe = pefile.PE(str(exe), fast_load=False)
    updates: dict[tuple[int, object, int], bytes] = {}
    used: set[tuple] = set()
    try:
        for type_id, name, lang, data in _resources(pe):
            if type_id == RT_STRING and isinstance(name, int):
                strings = parse_string_block(data)
                changed = False
                for index in range(16):
                    key = ("string", name, lang, index)
                    if key in wanted:
                        used.add(key)
                        strings[index] = wanted[key]
                        changed = True
                if changed:
                    updates[(RT_STRING, name, lang)] = build_string_block(strings)
            elif type_id == RT_MENU:
                keys = [k for k in wanted if k[0] == "menu" and k[1] == name and k[2] == lang]
                if not keys:
                    continue
                items = parse_menu(data)
                for key in keys:
                    item = _item_at(items, list(key[3]))
                    _label, accelerator, shortcut = split_menu_text(item.text)
                    item.text = join_menu_text(wanted[key], accelerator, shortcut)
                    used.add(key)
                updates[(RT_MENU, name, lang)] = build_menu(items)
    finally:
        pe.close()
    missing = set(wanted) - used
    if missing:
        raise ExeTextError(
            f"{len(missing)} translated engine strings no longer exist in {exe.name}; "
            "was a different executable selected?")
    return updates


def _apply_updates_windows(path: Path, updates: dict[tuple[int, object, int], bytes]) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32.BeginUpdateResourceW.restype = ctypes.c_void_p
    kernel32.BeginUpdateResourceW.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
    kernel32.UpdateResourceW.restype = ctypes.c_int
    kernel32.UpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                         ctypes.c_ushort, ctypes.c_void_p, ctypes.c_ulong]
    kernel32.EndUpdateResourceW.restype = ctypes.c_int
    kernel32.EndUpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_int]

    handle = kernel32.BeginUpdateResourceW(str(path), 0)
    if not handle:
        raise ExeTextError(f"Could not open {path.name} for resource editing (error {ctypes.get_last_error()}).")
    keep_alive = []
    try:
        for (type_id, name, lang), blob in updates.items():
            if isinstance(name, int):
                name_arg = ctypes.c_void_p(name)
            else:
                buffer = ctypes.create_unicode_buffer(str(name))
                keep_alive.append(buffer)
                name_arg = ctypes.cast(buffer, ctypes.c_void_p)
            data = ctypes.create_string_buffer(blob, len(blob))
            keep_alive.append(data)
            if not kernel32.UpdateResourceW(handle, ctypes.c_void_p(type_id), name_arg, lang,
                                            ctypes.cast(data, ctypes.c_void_p), len(blob)):
                raise ExeTextError(f"UpdateResource failed (error {ctypes.get_last_error()}).")
    except BaseException:
        kernel32.EndUpdateResourceW(handle, 1)  # discard
        raise
    if not kernel32.EndUpdateResourceW(handle, 0):
        raise ExeTextError(f"Could not save the updated resources (error {ctypes.get_last_error()}).")


def _check_no_appended_data(exe: Path) -> None:
    import pefile

    pe = pefile.PE(str(exe), fast_load=True)
    try:
        end = max((s.PointerToRawData + s.SizeOfRawData for s in pe.sections), default=0)
    finally:
        pe.close()
    if exe.stat().st_size > end + 0x1000:
        raise ExeTextError(
            f"{exe.name} carries extra data after its last section (an installer, archive or protection). "
            "Windows' resource updater could discard it, so KotoBridge will not rewrite this file.")


def write_translated_exe(source_exe: Path, output: Path, entries: list[TranslationEntry]) -> int:
    """Write a translated *copy* of ``source_exe`` to ``output``; return the strings written."""
    source_exe, output = Path(source_exe).resolve(), Path(output).resolve()
    if source_exe == output:
        raise ExeTextError("Choose a different file for the translated copy; the original is never overwritten.")
    if sys.platform != "win32":
        raise ExeTextError("Writing executable resources needs Windows (it uses the Windows resource-update API).")
    _check_no_appended_data(source_exe)
    updates = _plan_updates(source_exe, entries)
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_name(output.name + ".kotobridge-tmp")
    shutil.copy2(source_exe, temp)
    try:
        _apply_updates_windows(temp, updates)
        # Read the result back: every translated string must now be present.
        _verify(temp, updates)
        temp.replace(output)
    finally:
        if temp.exists():
            temp.unlink()
    return len(updates)


def _verify(path: Path, updates: dict[tuple[int, object, int], bytes]) -> None:
    import pefile

    pe = pefile.PE(str(path), fast_load=False)
    try:
        present = {(t, n, l): d for t, n, l, d in _resources(pe)}
    finally:
        pe.close()
    for key, blob in updates.items():
        if present.get(key) != blob:
            raise ExeTextError("The rewritten executable did not contain the new text; the copy was discarded.")
