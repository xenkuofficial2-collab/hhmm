# GARbro archive inspector

KotoBridge includes an Archive Inspector that uses a bundled inventory derived from
the MIT-licensed [morkt/GARbro](https://github.com/morkt/GARbro) repository.

## What is included

- A source-module inventory generated from the Compile Include entries in
  GARbro's ArcFormats/ArcFormats.csproj whose filenames start with Arc.
  This records source file, module name, family directory, and upstream URL.
- Exact signature candidates transcribed from selected GARbro archive readers:
  KiriKiri XP3, Malie LIB/LIBU, Ren'Py RPA, YU-RIS YPF, Nitro+ NPA,
  AliceSoft AFAH, CatSystem CsPack, and BGI/Ethornell Pack/BURI.
- Extension hints for common archive extensions. Hints for shared extensions
  such as .dat, .arc, and .pak are explicitly marked ambiguous.
- A folder scanner that does not follow symlinks, caps recursion depth and file
  count, and reads no more than 64 bytes from each regular file.

The source inventory currently contains 415 compiled Arc*-named source modules.
That number is a count of source modules, not a count of unique formats or a
claim that every module registers an active ArchiveFormat reader.

## Important scope boundary

This feature is metadata-only. It reports signature candidates and
extension-only hints. It does not parse archive directory structures, decrypt,
decompress, extract, preview, or modify archive payloads. A signature match is
not proof that an entire archive is valid or that a title-specific scheme is
available.

The upstream GARbro project targets .NET Framework 4.6 and separates its
GameRes, ArcFormats, and desktop GUI projects. KotoBridge's native engine
host currently targets .NET 10. This commit does not bundle GARbro's runtime or
copy its archive implementation. Full readers should be ported or integrated
individually behind a KotoBridge archive-provider interface, with their
dependencies and licensing reviewed and synthetic fixtures added before
advertising extraction support.

## Reproducibility and tests

The source-module list is derived from ArcFormats/ArcFormats.csproj in
GARbro's master branch. The signature tests use synthetic header bytes only;
they do not require or inspect any game files. The CI suite verifies signature
matching, ambiguity labels, nested-folder traversal, scan limits, and catalogue
loading.

## Attribution

GARbro is written by morkt and distributed under the MIT License. See
[the GARbro license](../licenses/GARBRO-LICENSE.txt) and
[the upstream notice](../licenses/GARBRO-NOTICE.md).
