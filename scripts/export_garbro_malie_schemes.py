"""Regenerate src/kotobridge/data/malie_schemes.json from GARbro's Formats.dat.

GARbro (https://github.com/morkt/GARbro, MIT) ships its per-title Malie keys inside
ArcFormats/Resources/Formats.dat: a "GARbroDB" header, a 4-byte version and a
zlib stream holding a .NET BinaryFormatter graph.  This script reads only the
Malie ``KnownSchemes`` dictionary; it needs no .NET runtime.

    python scripts/export_garbro_malie_schemes.py path/to/GARbro/ArcFormats/Resources/Formats.dat
"""
from __future__ import annotations

import json
import re
import struct
import sys
import zlib
from pathlib import Path

PRIM_BYTE, PRIM_UINT32 = 2, 15  # System.Runtime.Serialization.Formatters.Binary PrimitiveTypeEnumeration


def _read7(buf: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return value, pos


def export(formats_dat: Path) -> dict:
    blob = formats_dat.read_bytes()
    if blob[:8] != b"GARbroDB":
        raise SystemExit("Not a GARbro Formats.dat file.")
    raw = zlib.decompress(blob[12:])

    cam_def = re.search(rb"\x05(....)\x27GameRes\.Formats\.Malie\.LibCamelliaScheme", raw, re.S)
    cfi_def = re.search(rb"\x05(....)\x22GameRes\.Formats\.Malie\.LibCfiScheme", raw, re.S)
    if not cam_def or not cfi_def:
        raise SystemExit("Could not locate the Malie scheme class definitions in Formats.dat.")
    cam_meta = struct.unpack("<i", cam_def.group(1))[0]
    cfi_meta = struct.unpack("<i", cfi_def.group(1))[0]

    arrays: dict[int, tuple[int, bytes]] = {}
    for m in re.finditer(rb"\x0f(....)(....)([\x02\x0f])", raw, re.S):
        oid, length = struct.unpack("<ii", m.group(1) + m.group(2))
        prim = m.group(3)[0]
        if oid > 0 and 0 < length < 200:
            size = 1 if prim == PRIM_BYTE else 4
            arrays.setdefault(oid, (prim, raw[m.start() + 10 : m.start() + 10 + length * size]))

    def first_inline(def_match: re.Match, kind: str) -> dict:
        # The first instance of each class carries its values right after the class definition.
        start = raw.find(b"\x0a\x00\x00\x00", def_match.end())
        q = start + 4
        if kind == "camellia":
            return dict(kind=kind, key=struct.unpack_from("<i", raw, q + 1)[0], align=struct.unpack_from("<I", raw, q + 5)[0])
        return dict(kind=kind, key=struct.unpack_from("<i", raw, q + 1)[0], rot=struct.unpack_from("<i", raw, q + 6)[0], align=struct.unpack_from("<I", raw, q + 10)[0])

    objs: dict[int, dict] = {cam_meta: first_inline(cam_def, "camellia"), cfi_meta: first_inline(cfi_def, "cfi")}
    for meta, kind in ((cam_meta, "camellia"), (cfi_meta, "cfi")):
        for m in re.finditer(b"\x01(....)" + re.escape(struct.pack("<i", meta)), raw, re.S):
            p = m.start()
            oid = struct.unpack_from("<i", raw, p + 1)[0]
            if oid <= 0 or raw[p + 9] != 9:
                continue
            q = p + 9
            if kind == "camellia":
                objs[oid] = dict(kind=kind, key=struct.unpack_from("<i", raw, q + 1)[0], align=struct.unpack_from("<I", raw, q + 5)[0])
            elif raw[q + 5] == 9:
                objs[oid] = dict(kind=kind, key=struct.unpack_from("<i", raw, q + 1)[0], rot=struct.unpack_from("<i", raw, q + 6)[0], align=struct.unpack_from("<I", raw, q + 10)[0])

    # Dictionary entries: BinaryObjectString (key) immediately followed by a MemberReference (value).
    marker = b"\x27GameRes.Formats.Malie.LibCamelliaScheme\x0a\x00\x00\x00\x06"
    dict_start = raw.find(marker)
    if dict_start < 0:
        raise SystemExit("Could not locate the Malie KnownSchemes dictionary in Formats.dat.")
    dict_start += len(marker) - 1
    schemes: dict[str, dict] = {}
    pos = dict_start
    misses = 0
    while misses < 3 and pos < len(raw) - 16:
        if raw[pos] == 6:
            length, q = _read7(raw, pos + 5)
            if 0 < length < 80 and raw[q + length] == 9:
                name = raw[q : q + length].decode("utf-8")
                ref = struct.unpack_from("<i", raw, q + length + 1)[0]
                obj = objs.get(ref)
                if obj is None:
                    misses += 1
                else:
                    misses = 0
                    prim, key_bytes = arrays[obj["key"]]
                    entry = {
                        "algorithm": obj["kind"],
                        "alignment": obj["align"],
                        "key": list(struct.unpack(f"<{len(key_bytes)//4}I", key_bytes)) if prim == PRIM_UINT32 else key_bytes.hex(),
                    }
                    if obj["kind"] == "cfi":
                        rot_bytes = arrays[obj["rot"]][1]
                        entry["rotate_key"] = list(struct.unpack(f"<{len(rot_bytes)//4}I", rot_bytes))
                    schemes[name] = entry
                pos = q + length + 5
                continue
        pos += 1
    return schemes


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    schemes = export(Path(sys.argv[1]))
    out = Path(__file__).resolve().parents[1] / "src" / "kotobridge" / "data" / "malie_schemes.json"
    payload = {
        "upstream": "morkt/GARbro",
        "source": "ArcFormats/Resources/Formats.dat (GameRes.Formats.Malie.MalieScheme.KnownSchemes)",
        "license": "MIT (see licenses/GARBRO-LICENSE.txt)",
        "note": "Camellia 'key' = 52 expanded 32-bit words; CFI 'key' = 32 bytes as hex plus four 'rotate_key' words.",
        "schemes": schemes,
    }
    out.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(schemes)} Malie schemes to {out}")


if __name__ == "__main__":
    main()
