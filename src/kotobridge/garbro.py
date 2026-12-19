from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence


class GarbroError(RuntimeError):
    """GARbro host is unavailable or rejected an archive operation."""


HOST_FILENAME = "KotoBridge.GARbroHost.exe"
DEFAULT_TIMEOUT_SECONDS = 60 * 60


def _find_host() -> Path:
    configured = os.environ.get("KOTOBRIDGE_GARBRO_HOST")
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured).expanduser())

    executable_dir = Path(sys.executable).resolve().parent
    repository_root = Path(__file__).resolve().parents[2]
    candidates.extend(
        (
            executable_dir / "garbro" / HOST_FILENAME,
            executable_dir / HOST_FILENAME,
            repository_root / "build" / "garbro-host" / HOST_FILENAME,
            repository_root / "native" / "KotoBridge.GARbroHost" / "bin" / "Release" / "net48" / HOST_FILENAME,
        )
    )

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    searched = "\n".join(str(path) for path in candidates)
    raise GarbroError(
        "The GARbro archive runtime is not installed with this KotoBridge build. "
        "Reinstall the complete Windows package or set KOTOBRIDGE_GARBRO_HOST.\n"
        "Searched:\n" + searched
    )


def _run(arguments: Sequence[str], *, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    host = _find_host()
    try:
        completed = subprocess.run(
            [str(host), *[str(argument) for argument in arguments]],
            cwd=str(host.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise GarbroError(f"GARbro did not finish the operation within {timeout} seconds.") from exc
    except OSError as exc:
        raise GarbroError(f"Could not start the GARbro archive runtime: {exc}") from exc

    output = completed.stdout.strip()
    try:
        result = json.loads(output) if output else {}
    except json.JSONDecodeError as exc:
        detail = completed.stderr.strip() or output[:1000] or "No output was returned."
        raise GarbroError(f"GARbro returned an invalid response: {detail}") from exc

    if not isinstance(result, dict):
        raise GarbroError("GARbro returned an unexpected response type.")
    if completed.returncode != 0 or not result.get("success"):
        raise GarbroError(str(result.get("error") or completed.stderr.strip() or "GARbro operation failed."))
    return result


def archive_catalog() -> dict[str, Any]:
    """Return the archive formats discovered by GARbro at runtime."""
    return _run(("catalog",), timeout=120)


def inspect_archive(archive_path: Path | str) -> dict[str, Any]:
    """Open an archive with GARbro and return its validated internal directory."""
    original = Path(archive_path).expanduser()
    if original.is_symlink():
        raise GarbroError("The selected archive must be a regular, non-linked file.")
    path = original.resolve(strict=True)
    if not path.is_file():
        raise GarbroError("The selected archive must be a regular, non-linked file.")
    return _run(("inspect", str(path)))


def extract_selected(
    archive_path: Path | str,
    output_folder: Path | str,
    entry_names: Sequence[str],
) -> dict[str, Any]:
    """Extract only the named entries into a new or empty destination folder."""
    if not entry_names:
        raise GarbroError("Select at least one archive entry to extract.")

    original = Path(archive_path).expanduser()
    if original.is_symlink():
        raise GarbroError("The selected archive must be a regular, non-linked file.")
    archive = original.resolve(strict=True)
    if not archive.is_file():
        raise GarbroError("The selected archive must be a regular, non-linked file.")

    output = Path(output_folder).expanduser().resolve()
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise GarbroError("Choose a new or empty output folder.")

    manifest_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".json",
            prefix="kotobridge-garbro-",
            delete=False,
        ) as manifest:
            json.dump(list(entry_names), manifest, ensure_ascii=False)
            manifest_path = Path(manifest.name)

        return _run(("extract-selected", str(archive), str(output), str(manifest_path)))
    finally:
        if manifest_path is not None:
            manifest_path.unlink(missing_ok=True)
