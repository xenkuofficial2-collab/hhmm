# GARbro runtime integration

KotoBridge uses GARbro as an out-of-process archive provider rather than
reimplementing its archive formats inside the .NET 10 script host.

## Runtime architecture

- The pinned upstream GameRes and ArcFormats projects are compiled for
  .NET Framework 4.8 during the Windows CI build.
- KotoBridge.GARbroHost.exe loads GameRes.dll and the dynamically discovered
  ArcFormats.dll beside it.
- The helper exposes JSON commands: catalog, inspect, and extract-selected.
- Python calls the helper through src/kotobridge/garbro.py.
- KotoBridge's existing engine parsers continue to parse extracted scripts.
  Archive recognition does not imply that a new script engine parser exists.

## Archive operations

catalog reports GARbro's archive readers and their declared extensions,
signatures, and writer capability.

inspect <archive> opens a candidate and returns the validated archive format
and internal file list.

extract-selected <archive> <output-folder> <manifest.json> streams only
selected entries into an empty output directory. Entry paths are validated,
symbolic-link traversal is rejected, and extraction is bounded to 1 GiB per
entry and 16 GiB total.

This runtime stage does not automatically unpack every file in a game folder.
KotoBridge should first inspect archives, select likely script entries based
on the enabled engine parsers, and extract only those entries to a temporary
project workspace. Large audio, image, movie, and voice payloads should remain
in the source archive unless a user explicitly selects them.

## Rebuild boundary

GARbro exposes ArchiveFormat.CanWrite and ArchiveFormat.Create. A format
reader being able to open an archive does not mean that GARbro can rebuild it.
KotoBridge reports writer capability and will not claim a translated archive
can be repacked until a format-specific round-trip test succeeds.

## Current integration boundary

This helper is a first runtime integration slice. It provides the real upstream
archive reader set, structured archive listing, and selected-entry extraction.
It does not yet route archive-contained scripts automatically into every
KotoBridge engine adapter or rebuild translated files into all formats.

The helper targets .NET Framework 4.8. Windows systems without that framework
runtime will need it installed. The main Python UI and native .NET 10 engine
host remain unchanged.

## Tests

CI creates a synthetic plain Malie LIB archive, asks the helper to inspect it,
then extracts its selected exec.dat entry and verifies the bytes. The fixture
contains no game or user data.
