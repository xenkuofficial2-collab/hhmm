# Changelog

## Unreleased — Malie EXEC parser fixes, new settings window

- **Fixed "Stream length must be non-negative and less than 2^31 - 1 - origin" when reading a Malie EXEC.** Select-menu entries that are plain numbers (values such as `0x80000001`) were treated as string pointers and the parser tried to seek to them. Only entries that point inside the VM data block are read as menu strings now.
- Fixed three more failures that were hiding behind it on the same file: popping an empty VM stack aborted parsing (it now reads as 0), a jump whose operand is not a command boundary aborted parsing (it is kept unresolved and written back unchanged), and a message call that carries a string pointer instead of a dialogue index crashed chapter building (it is skipped, as it has no dialogue line).
- Relaxed the jump-table end check, which rejected tables that correctly stop at `MALIE_END`.
- Checked against a real 6.5 MB EXEC: the data-string block is still reconstructed byte-for-byte, so the round-trip check used before patching is unaffected.
- New RuneTranslate-style **Settings** window (sidebar, provider list with status, key save/test, default provider, theme, languages).

## 0.3.17 — Camellia fix, all GARbro Malie schemes, key finder, themes and quality check

- **Fixed the Malie "could not find a script resource" failure on encrypted games such as Kaminoyu.** The fourth Camellia lookup table (S4) was built with a plain shift instead of a byte rotation, so every entry from 0x80 upward was wrong and no real archive header could decrypt. Encrypt and decrypt shared the mistake, so the round-trip tests passed. The tables now match GARbro's tables entry for entry.
- Bundled GARbro's complete Malie scheme database (43 titles, Camellia and CFI) as `data/malie_schemes.json`, regenerable with `scripts/export_garbro_malie_schemes.py`. Encrypted archives are matched by their own content, so renamed folders work. The GARbro-backed project creation from 0.3.16 is unchanged.
- **Find key from running game / memory dump:** for titles that are not in the database, KotoBridge scans a running game's memory (or a dump file) for the expanded Camellia key and accepts it only after it decrypts your own archives' headers. The key is saved as `kotobridge-malie-profile.json`.
- **Light / dark / system theme**, a **Quality check** (tags, leftover Japanese, glossary, line length, brackets, inconsistent translations with one-click unify) and a **command palette** (Ctrl+K).
- Fixed the Malie diagnostics dialog showing literal `\n` and the "Find & replace" button label.
- Added `numpy` as a dependency (used by the key finder).

## 0.3.16 — GARbro-backed Malie project creation

- Connected the bundled GARbro archive readers to Malie project creation instead of limiting GARbro to manual archive browsing.
- KotoBridge now tries its validated native Malie LIB/LIBU readers first, then uses GARbro to inspect other detected archive candidates and extract named EXEC entries.
- When no named EXEC is present, only a bounded set of small `.dat`/`.bin`/`.exec` archive entries is probed; a candidate is accepted only when the built-in Malie VM parser returns translatable rows.
- GARbro-only Malie archive entries are explicitly marked read-only until KotoBridge has a validated writer for their format. Existing native LIB/LIBU write-back remains unchanged.
- Added a project-creation regression test for a Malie EXEC stored inside a GARbro-readable archive.



## 0.3.13 — Malie diagnostics scope and GARbro compatibility map

- Clarified what encrypted-header misses, the standard LIBP marker check, and raw-EXEC size-limit skips do and do not establish.
- Added a GARbro source-reference compatibility map separating script archive handlers from image asset handlers.
- Added a test to keep diagnostic interpretation explicit; no archive acceptance rules or content readers changed.

## 0.3.12 — Malie LIBP key fingerprint diagnostics

- Added a read-only known-plaintext fingerprint for the standard encrypted LIBP root index record at offset 0x10.
- The fingerprint is reported when the selected profile fails both LIBP and LIBU header checks. It reads only one 16-byte block and never accepts an archive by itself.
- Added tests for matching and mismatched profiles.


## 0.3.11 — Malie raw EXEC identification fallback

- Added a bounded fallback that tests small opaque `.dat`, `.bin`, and `.exec` candidates as loose Malie EXEC resources when no named EXEC or readable archive is found.
- Candidates are passed to the built-in VM parser only under strict per-file, combined-size, and file-count limits; acceptance requires a successful parser round trip and translatable rows.
- Large data archives remain inventory-only. The diagnostic now reports which small candidates were accepted, rejected, or skipped without modifying source files.
- Added tests for raw EXEC discovery, source-file immutability, and oversized-candidate skipping.


## 0.3.10 — Malie CFI profiles and GARbro archive coverage

- Added the Malie CFI block transform natively, including the inverse operation needed for encrypted archive patch rebuilding.
- Added validated per-game JSON profiles for Camellia and CFI; keys are supplied for the exact title and never guessed.
- Extended Malie candidate inventory to include GARbro's `.sdp` LIB alias and encrypted `.libu` files.
- Added fixed-vector CFI tests, encrypted LIBU extraction/rebuild coverage, invalid profile checks, and inventory tests.
- GARbro's MGF and DZI image resources and other non-script formats remain separate asset-preview work; this release does not claim full GARbro compatibility.


## 0.3.9 — Projects home screen and KiriKiri XP3 support

- Reworked the Projects home screen to match the supplied clean layout, with New project, Import patch, Queue, Settings and About actions.
- Added a native New Project dialog with game-folder browsing, project naming, source/target language selection and engine scan feedback.
- Saved project names and language preferences in the existing project file schema, with backward-compatible defaults for older project files.
- Added a saved-project translation queue showing pending line counts and allowing a selected project to open and start translation.
- Added a KiriKiri/KAG XP3 reader for standard archives with plain or zlib-compressed indexes and plain or zlib-compressed segments.
- Added append-only XP3 rebuilding for changed KAG scripts; untouched entry payloads remain byte-for-byte intact and rebuilt archives are reopened and verified.
- Encrypted entries, continuation-index chains, executable-embedded XP3 files and game-specific scrambling remain unsupported rather than being guessed.
- Added tests for XP3 parsing, compressed content, unsafe paths, ciphertext refusal, append-only patching, KAG adapter routing and project metadata persistence.

## 0.3.8 — Encrypted Kaminoyu LIBU support

- Added a profile-gated reader for Camellia-encrypted Malie LIBU archives, including nested Unicode-name directories and EXEC discovery.
- Added append-only encrypted LIBU patch rebuilding: changed EXEC payloads are appended, affected index blocks are rewritten, untouched payload ciphertext is preserved, and output is reopened and verified.
- The Kaminoyu scan now tests both encrypted LIBP and LIBU layouts instead of treating a non-LIBP header as a cipher failure.
- Added synthetic nested-LIBU extraction, patch round-trip, ciphertext-preservation and adapter-scanner tests. The actual installed game's archive scan is still required to confirm which layout it uses.

## 0.3.7 — Kaminoyu Camellia profile fix

- Fixed the Malie Camellia S-box generator to use 8-bit byte rotations, matching the published Malie lookup tables. The previous 32-bit rotations could pass paired round-trip tests while still failing to decrypt real game headers.
- Added fixed-value regression checks against the reference S-box table entries, in addition to cipher round-trip and archive-structure tests.
- Improved Malie diagnostics to show which candidate archives were tested against the Kaminoyu profile and whether each decrypted to a validated LIBP index.
- Updated the error dialog so it no longer says all encrypted LIBP archives are unsupported.
- The exact installed game's archive bytes still need to pass the new profile scan and an EXEC round-trip before in-game compatibility can be confirmed.

## 0.3.6 — RuneTranslate-style editor and Kaminoyu archive support

- Reworked the editor around RuneTranslate's compact workspace structure: a slim navigation bar, compact translation/patch toolbar, progress strip, file tree with per-file completion bars, status filters, and source/translation table.
- Added editor actions for Go to line and Find & replace.
- Added profile-gated Camellia-encrypted Malie LIBP reading for Kaminoyu, with strict decrypted header, index, offset-table, file-bound and path validation.
- Changed encrypted LIBP patching to update the encrypted metadata and append only changed EXEC payloads; untouched payload ciphertext is copied byte-for-byte instead of decrypting and re-encrypting multi-gigabyte asset files.
- Added synthetic encrypted-archive tests covering profile validation, offset-dependent block transforms, EXEC lookup, append-only patching, unchanged ciphertext, and alignment gaps.
- The actual Kaminoyu game archives were not supplied for this update, so real-edition extraction and an in-game translated-copy test are still outstanding.

## 0.3.5 — RuneTranslate-inspired workspace and provider cleanup

- Rebuilt the project landing page and editor workspace around a project library, compact translation toolbar, slim progress strip, file tree, status filters, and editable translation table.
- Added a compact Malie diagnostics dialog with expandable resource inventory and a copy-report action.
- Removed the Ollama connector, localhost model-server calls, model settings, and provider-specific tests. The app now offers DeepL API and optional offline Argos Translate only.
- Kept Malie detection and extraction status separate: unsupported or encrypted archives are not reported as extracted.


## 0.3.4 — editor workspace redesign and Malie resource diagnostics

- Reworked the desktop editor into a clean, light workspace with a compact action toolbar, file tree, status filters, speaker/source/translation columns, search and progress strip, using RuneTranslate's high-level editor layout as a reference while retaining KotoBridge's own implementation.
- Added file-tree filtering and All/Pending/Translated/Edited/Failed views, and made manual translation edits show as Edited.
- Expanded Malie archive signature probing to generic .bin/.pak/.arc/.pac/.pck candidates; plain LIB/LIBU containers are opened only when their signatures match.
- Recognized numbered EXEC archive entries such as exec1.dat and exec_01.dat.
- Replaced the generic no-EXEC error with a resource inventory showing candidate paths, file sizes and first-byte signatures; unknown/encrypted resources are not rewritten.
- Added regression tests for generic-extension LIB containers, numbered EXEC entries and resource diagnostics.

## 0.3.3 — Malie archive validation and recursive inventory

- Expanded Malie resource discovery to bounded nested data-folder traversal without following symlinks.
- Hardened plain LIB/LIBU rebuilds with unique temporary staging, on-disk reopen/validation, replacement-byte checks, duplicate case-insensitive path rejection, and refusal to overwrite existing output.
- Added byte-identical no-change archive tests that preserve non-zero gaps and trailing unindexed bytes.
- Fail closed on opaque .lib containers and explicitly named/clear-marker LIBP archives instead of silently skipping possible script containers.
- Documented that generic encrypted .dat archives remain unclassified until the exact game key/profile is validated.

## 0.3.2 — Native LIB/LIBU archive support

- Added a built-in Python reader/rebuilder for plain Malie LIB and Unicode-name LIBU archives, including nested directory entries.
- Added bounds checks for archive sizes, entry counts, nesting depth, file offsets, names and path traversal.
- Added extraction of EXEC entries from unencrypted LIB/LIBU archives and reinsertion of translated EXEC resources.
- Rebuilds only the containing archive and preserves unchanged payloads plus original gaps/padding while recalculating index offsets.
- Added synthetic flat/nested LIB and LIBU archive tests and end-to-end adapter tests for archived EXEC extraction and patch staging.

## 0.3.1 — Native Malie VM EXEC support

- Integrated the MIT-licensed MalieScriptEditor MSELib parser/rebuilder into KotoBridge EngineCore, preserving its license and attribution.
- Added the internal EngineHost Malie JSONL extraction/reinsertion protocol; no separate Malie application or runtime is required.
- Added extraction for loose EXEC dialogue, chapter/speaker context, character names and choices.
- Added source-row, role and index validation, protected-token checks, bounded parser inputs, and byte-identical no-change round-trip gates before extraction and after rebuilding.
- Added a Malie adapter that stages only the changed loose EXEC resources for translated-copy and installable delta ZIP export.
- Added a Windows CI-only temporary integration fixture that extracts, edits, rebuilds and re-parses the upstream sample EXEC without committing or packaging it.
- Added adapter tests for extraction mapping, delta staging, placeholder protection, and path safety.

## 0.3.0 — Standalone native engine core

- Integrated 123 selected C# engine-core source files from VNTextPatch-net8 into `native/KotoBridge.EngineCore`, preserving the upstream MIT notice and attribution.
- Added the KotoBridge EngineHost: a self-contained .NET 10 process used internally by the Python application for engine extraction/reinsertion. The release workflow bundles it inside KotoBridge; users do not install or launch VNTextPatch separately.
- Added built-in engine catalog entries for AdvHD, ArcGameEngine, Artemis, BGI/Ethornell, CatSystem2, Cyberworks, KaGuYa, KiriKiri/KAG/TJS/SOC, Majiro, Musica, Mware, Propeller, Qlie, RealLive, ShSystem, Silky's/AI6WIN, Softpal, SystemNNN, TmrHiro, Whale, and YU-RIS.
- Added explicit format selection for ambiguous file extensions and safe script-file enumeration that skips symlinked/reparse-point content.
- Converted plain-text KiriKiri TJS to KotoBridge's JSONL string pipeline; TJS source and compiled bytecode are dispatched internally.
- Disabled automatic YU-RIS executable modification and retained the executable exclusion rules in installable translation patches.
- Added native engine discovery/reinsertion tests and a Windows end-to-end TJS host round-trip test.
- Switched to Qt Essentials rather than bundling unused WebEngine/PDF/3D modules to reduce the standalone app payload.
- Updated the Windows workflow to build, validate, test, and bundle the internal native engine host.

## 0.2.1 — Malie System identification

- Added a read-only Malie System PE inspector (PE32/PE32+, import table, embedded engine markers).
- Added shallow inventory for likely Malie LIB/LIBP/LIBU/DAT resources and `data/system/exec.dat`.
- Added a Malie adapter that blocks extraction and patch writing until a real game archive/EXEC round trip is tested.
- Documented the probable Kami no Yu target and Malie format research.

## 0.2.0 — Visual-novel patch workflow

- Re-centered the application on file-based visual-novel localization and English patch creation; no OCR or on-screen overlay workflow.
- Added initial adapters for RPG Maker MV/MZ, Ren'Py, KAG/Kirikiri loose scripts, and TyranoScript.
- Added JSON/CSV import, translation-only `.kbpatch` interchange, and installable translation-only ZIP patch generation.
- Added patch application with source-hash preflight, payload integrity checks, backup creation, traversal/symlink/executable rejection, and rollback attempts.
- Changed patch building to stage only engine-written changed files instead of copying or scanning unchanged game assets.
- Added structured JSON batch translation, placeholder-preservation validation, local SQLite translation memory, glossary, and project style notes.
- Added DeepL legacy Free and API Developer allowance checks.

Development status: the .NET EngineCore build has passed on a Windows runner. The newest test run is checking the updated Python engine-aware project path and native host integration.

## 0.2.1 — Malie System identification

- Added a read-only Malie System PE inspector (PE32/PE32+, import table, embedded engine markers).
- Added shallow inventory for likely Malie LIB/LIBP/LIBU/DAT resources and `data/system/exec.dat`.
- Added a Malie adapter that clearly blocks extraction and patch writing until a real game archive/EXEC round trip is tested.
- Added `scripts/inspect_malie.py` and synthetic PE/inventory tests.
- Documented the probable Kami no Yu target and external tool research.
- 59 automated tests pass.

## 0.2.0 — Visual-novel patch workflow

- Re-centered the application on file-based visual-novel localization and English patch creation; no OCR or on-screen overlay workflow.
- Added native extraction and reinsertion for RPG Maker MV/MZ JSON, loose Ren'Py `.rpy` scripts/string tables, loose KAG/Kirikiri `.ks`, and TyranoScript loose scenario `.ks` files.
- Added an optional, separately installed VNTextPatch-net8 backend for additional engine formats.
- Added JSON/CSV import, translation-only `.kbpatch` interchange, and installable translation-only ZIP patch generation.
- Added patch application with source-hash preflight, payload integrity checks, backup creation, traversal/symlink/executable rejection, and rollback attempts.
- Changed patch building to stage only engine-written changed files instead of copying or scanning unchanged game assets.
- Added Ollama JSON batch translation, placeholder-preservation validation, local SQLite translation memory, glossary, and project style notes.
- Added DeepL legacy Free and current API Developer free-allowance support, including usage checks and a 1,000,000-character hard stop for Developer keys.
- Added Windows GitHub Actions packaging and a test-before-build step.

Development status: core automated tests pass. The GUI and Windows executable still require a real Windows launch/build test, and VNTextPatch integration still needs a live round-trip against an installed backend and a real game.
