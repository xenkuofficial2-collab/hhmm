# Engine and archive roadmap

The list below is a development target, not a promise that every game using an engine will work. A supported adapter must be verified against representative sample files and pass a no-original-modification test plus an extraction/reinsertion round trip.

## Integrated native engines

The core parser catalog is integrated in `native/KotoBridge.EngineCore`; KotoBridge's engine host is built into the Windows app. The roadmap below distinguishes parser integration from title-level testing and remaining archive formats.

### Parser integration targets already present

AdvHD, ArcGameEngine, Artemis, BGI/Ethornell, CatSystem2, Cyberworks C,system, KaGuYa, KiriKiri/KAG/TJS, Majiro, Musica, Mware, Propeller, Qlie, RealLive, Ren'Py, ShSystem, Silky's/AI6WIN, Softpal, SystemNNN, TmrHiroAdvSystem, Whale, YU-RIS, and Malie System (loose EXEC, plain LIB/LIBU/SDP, and profile-validated encrypted LIBP/LIBU using Camellia or CFI).

### Other built-in adapters outside EngineCore

These are supported by KotoBridge's Python adapters or generic interchange layer rather than the native EngineCore catalog:

- RPG Maker MV/MZ JSON game data.
- Loose TyranoScript scenario `.ks` files (not packed `app.asar`).
- Loose KiriKiri/KAG scenario scripts and standard unencrypted XP3 `.ks` entries.
- Generic CSV/JSON string tables.

Their presence in the application does not imply support for every archive or compiled format used by those engines.

### Remaining engine work

| Engine | Main formats / tools | Remaining work |
|---|---|---|
| Ren'Py | `.rpy`, `.rpyc`, `.rpa` | Improve conditional/multiline parsing and add compiled-only/packed archive workflows after representative-game validation |
| Kirikiri / KAG | `.ks`, `.soc`, `.tjs`, `.xp3` | Validate standard XP3 support against representative game editions; add continuation-index, executable-embedded and game-specific encrypted/scrambled variants only with verified fixtures |
| TyranoScript | `data/scenario/*.ks`, `app.asar` | Patch only supported loose scenario files first; later add a safe ASAR extract/repack adapter |
| NScripter | `.txt`, `.nsa`, `.sar`, `.dat` | Text extraction and archive patching with tested encoding preservation |
| Artemis | `.asb`, `.ast`, `.art` | Validate archive profiles and lossless reinsertion against representative game editions |
| CatSystem2 | `.cst`, `.int` | Verify the integrated `.cst` parser across game variants; investigate remaining `.int` resources and game-specific key limitations |
| YU-RIS | indexed `.ybn` scripts, `.ypf` | Validate YU-RIS script profiles and implement additional YPF archive support where safe |

## Priority 2: RPG-style visual novels and engines

- RPG Maker XP / VX / VX Ace: Ruby Marshal `.rxdata`, `.rvdata`, `.rvdata2`, and RGSSAD archives.
- WOLF RPG Editor: `.dat` and game-specific patch workflow.
- Unity: localization tables and text assets only when the serialized format can be safely parsed and rebuilt; do not blindly rewrite AssetBundles.
- Godot: `.po`, `.mo`, CSV, JSON and project localization resources when available as loose files.

## Translation/editor features

- Scene and chapter grouping, speaker filters, duplicate-line linking, character-name table, and per-character voice/style rules.
- Better neighboring-line context: scene summaries, speaker memory, and glossary enforcement.
- Batch translation queue with pause/resume, retries, and rate-limit handling.
- XLIFF 1.2/2.0, PO/POT, YAML, JSONL, and spreadsheet interchange.
- Dialogue QA: untranslated text, duplicate/near-duplicate terms, placeholder validation, suspiciously short translations, and script syntax validation.
- Patch installer verifies payload hashes and original-game hashes, rejects unsafe paths/symlinks, backs up changed files, and attempts rollback on write failure. Format-specific installers still need testing.

## Safety rules for future adapters

- No archive is rewritten unless its container format and compression/encryption behavior are understood.
- Do not bundle executables, launchers, proxy DLLs, original music, or game artwork in translation-only patches.
- Require an explicit warning and backup plan for any adapter that must replace original game script files.
- Never execute a user-supplied fix script or patch plugin as part of opening a translation project.

## Malie System

- [x] Static PE identification (PE32/PE32+, imported DLL names, embedded engine markers).
- [x] Bounded recursive inventory of nested data resources without following symlinks.
- [x] Integrate a native Malie VM parser/rebuilder (MIT MSELib source) into EngineCore.
- [x] Extract dialogue, chapter/speaker context, character names and choices from loose EXEC files.
- [x] Require byte-identical no-change save before extraction and after reinsertion.
- [x] Read nested EXEC entries from unencrypted LIB and LIBU archives.
- [x] Rebuild plain LIB/LIBU archives while preserving untouched payloads, original gaps and padding.
- [x] Reopen and verify rebuilt archives; reject duplicate entry paths and existing output collisions.
- [x] Add a native CFI decrypt/encrypt implementation and per-game Camellia/CFI profile loader.
- [x] Inventory the GARbro `.sdp` LIB alias and include `.libu` encrypted profile candidates.
- [ ] Verify the supplied per-game profile against the user's exact *Kami no Yu* archive bytes; do not guess keys or silently skip resources.
- [ ] Verify translated patches by launching the exact game edition in a copied game folder.

Current target: probable *Kami no Yu* based on the folder name and Malie executable metadata. The earlier supplied files did not include the game's actual data archive or loose EXEC resource, so title-specific compatibility is not yet verified.


## GARbro compatibility scope

GARbro is a general visual-novel resource browser, not just a dialogue parser. Its catalogue includes archive containers, image and audio resources, and engine-specific script/resource formats. KotoBridge tracks these as three different capabilities:

- **Translation parsers:** extract, preserve and reinsert translatable strings.
- **Archive containers:** list and extract entries; rebuilding is enabled only when round-trip tests exist.
- **Asset previews:** image/audio/video resources useful during localization but not themselves dialogue parsers.

Recognising an archive header is not the same as supporting the game's scripts. The complete GARbro catalogue is a staged compatibility project. Malie MGF (PNG-wrapped image) and DZI (tiled image descriptor) remain asset-preview targets, not script formats.
