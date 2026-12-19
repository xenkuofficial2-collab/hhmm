from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from kotobridge.engines.malie_probe import inspect_malie_game_folder  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read-only Malie System game-folder inspection; does not run game executables."
    )
    parser.add_argument("game_folder", type=Path, help="Path to a game's root folder")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args()

    report = inspect_malie_game_folder(args.game_folder)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"Engine: {report.engine} ({report.confidence})")
        print(f"Root: {report.root}")
        if report.executable:
            print(f"Executable: {report.executable}")
        print(
            "PE:",
            f"{report.pe.machine if report.pe else 'n/a'} / {report.pe.pe_kind if report.pe else 'n/a'}",
        )
        print("Imports:", ", ".join(report.pe.imported_dlls or []) if report.pe else "n/a")
        print("Archives:", ", ".join(report.data_archives or []) or "none detected")
        print("EXEC files:", ", ".join(report.loose_exec_files or []) or "none detected")
        print("Support files:", ", ".join(report.malie_support_files or []) or "none detected")
        for note in report.notes or []:
            print(f"Note: {note}")
    return 0 if report.engine == "Malie System" else 2


if __name__ == "__main__":
    raise SystemExit(main())
