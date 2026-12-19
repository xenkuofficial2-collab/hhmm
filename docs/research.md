# Research notes and third-party integration

This project is a file-based visual-novel localization and patching workbench. The user flow is: identify/extract game scripts, translate and review strings, reinsert them into the game files, and package only the changed files as a patch.

## Strong reference projects

### Integrated native engine source: VNTextPatch-net8

- Source reference: https://github.com/rafael-vasconcellos/VNTextPatch-net8
- Upstream commit integrated: `abd6c85a8447e996b57d73d3c35d4b5397d5b115`
- Upstream license: MIT; the original notice is preserved in `native/KotoBridge.EngineCore/UPSTREAM-LICENSE.txt`.
- KotoBridge contains 123 selected C# engine-core source files under `native/KotoBridge.EngineCore/`, with the namespace adapted to `KotoBridge.EngineCore`.
- The parsers and reinserters are compiled into KotoBridge's internal EngineCore and hosted by `native/KotoBridge.EngineHost/`. The Windows release publishes this host as a self-contained executable inside the KotoBridge app folder. KotoBridge does not execute or require the upstream VNTextPatch CLI, a separate installation, or a separately downloaded runtime.
- The Python application sends structured JSONL extraction/insertion operations to the bundled host. Translation, project files, glossary, translation memory, provider selection, UI, and delta patch packaging remain KotoBridge-owned.
- KotoBridge modifications include explicit parser selection when extensions overlap, safe bounded script-file enumeration, structured parser error reporting, standard JSONL string handling for plain-text TJS, and disabling the upstream YU-RIS path that could patch a game executable automatically.
- Optional spreadsheet, Google Docs, Markdown, and YAML interchange features from the upstream application were not included; KotoBridge has its own translation project and CSV/JSON interchange.
- The upstream project's advertised list is a format-support map, not a per-title guarantee. Encrypted, packed, modified, or version-specific game resources still require real-game extraction/reinsertion tests.

### Integrated engine families

AdvHD, ArcGameEngine, Artemis, Buriko General Interpreter/Ethornell, CatSystem2, Cyberworks C,system, KaGuYa, KiriKiri/KAG (including KAG text and SOC), KiriKiri TJS (source and compiled), Majiro, Musica, Mware, Propeller/Stuff Script, Qlie, RealLive, Ren'Py, ShSystem, Silky's/AI6WIN, Softpal, SystemNNN, TmrHiroAdvSystem, Whale, and YU-RIS are represented in the built-in catalog. The actual extension-to-parser mapping and disambiguation behavior is maintained in `src/kotobridge/engines/native_engine.py` and `native/KotoBridge.EngineHost/Program.cs`.

### RPGMTL

- Repository: https://github.com/MizaGBF/RPGMTL
- Useful formats: JSON, JavaScript, CSV, INI, TXT, Ruby Marshal, RGSS archives, Ren'Py \`.rpy\`, KAG \`.ks\`/\`.tjs\`, YU-RIS, and other script formats.
- Useful design reference: extraction into editable translation data and safe reinsertion. Its documentation warns that user-defined patch/fix code can execute, which supports KotoBridge's decision to keep \`.kbpatch\` data-only and never execute patch scripts.
- The exact license and any code reuse must be checked against the repository's current LICENSE before considering it as a dependency. No RPGMTL source code is copied into KotoBridge.

### Wolf Trans

- Repository: https://github.com/elizagamedev/wolftrans
- License: MPL-2.0.
- Useful reference for extracting and reinserting WOLF RPG Editor strings while keeping a separate translation-patch directory.
- Not integrated yet.


### KiriKiri XP3 archive handling

- KotoBridge uses [GARbro's XP3 reader](https://github.com/morkt/GARbro/blob/master/ArcFormats/KiriKiri/ArcXP3.cs) as a format reference; no GARbro code or runtime is bundled.
- KotoBridge's independent `src/kotobridge/engines/xp3.py` reader validates the standard XP3 signature, index pointer, plain/zlib index records, UTF-16LE resource names, segment bounds, and declared packed/unpacked lengths.
- The KAG adapter discovers `.ks` scenario entries in standard XP3 archives, extracts their dialogue through the existing KAG line parser, and stages translated archives separately from the original game folder.
- The writer appends replacement script payloads and a new plain XP3 index. Untouched archive bytes and file payloads are retained, and the staged archive is reopened to verify replacement contents.
- Current limits are explicit: encrypted XP3 entries, continuation-index chains, executable-embedded XP3 containers, game-specific encryption and scrambled script variants are not supported. The adapter refuses unsupported entry flags rather than guessing a cipher.

### KirikiriTools

- Repository: https://github.com/arcusmaximus/KirikiriTools
- Useful for understanding scrambled/compressed KiriKiri scripts and XP3 workflows.
- Some functionality is Windows-specific and some games need their own decryption handling. KotoBridge does not modify encrypted archives or add proxy DLLs automatically.

## Research decisions

1. Keep file patching separate from on-screen OCR/overlay translation. Screen translation is not a goal of this project.
2. Keep translation UI, glossary, translation memory, provider selection, project files, and the engine runtime inside KotoBridge. EngineCore parsers are compiled into the app rather than launched as separate programs.
3. Never rewrite an unknown or encrypted archive. An engine adapter must pass extraction/reinsertion round-trip tests before support is advertised.
4. Preserve variables, markup, and engine control tokens. Reject translations that drop protected tokens.
5. Keep the original installation untouched. Build a separate translated copy for testing.
6. Make distributable patches delta-only: each engine adapter writes only modified script/data files to staging, KotoBridge hashes those candidates against their originals, omits unchanged files, and excludes executable/launcher extensions. This avoids copying or hashing large unrelated assets.
7. Keep \`.kbpatch\` as a translation-data interchange format. It contains strings and source identifiers only, not executable patch scripts or game data.
8. Use the official DeepL API or the optional offline Argos library. KotoBridge does not bundle or start a background model server.
9. Keep API keys on the user's machine. Never embed a shared key in the app or repository.
10. Release builds must bundle the native engine host self-contained; end users must not install .NET or a separate engine parser.

## DeepL API status checked 2026-12-18

DeepL's current Help Center says the API Developer plan has a one-time total allowance of 1,000,000 translated characters, after which the account must upgrade; the legacy API Free plan is no longer available to new subscribers. DeepL's current Developer quickstart uses \`https://api.deepl.com\`. KotoBridge supports both existing \`:fx\` legacy Free keys (using \`api-free.deepl.com\`) and Developer keys without that suffix. For Developer keys it first queries \`/v2/usage\`, refuses accounts reporting a higher-than-free tier limit, and applies its own hard stop at 1,000,000 source characters before sending each batch. If usage cannot be verified, the key is blocked.

## External sources

- [VNTextPatch-net8 README and engine list](https://github.com/rafael-vasconcellos/VNTextPatch-net8#readme)
- [VNTextPatch-net8 CLI usage](https://github.com/rafael-vasconcellos/VNTextPatch-net8#usage)
- [RPGMTL README](https://github.com/MizaGBF/RPGMTL)
- [Wolf Trans](https://github.com/elizagamedev/wolftrans)
- [KirikiriTools](https://github.com/arcusmaximus/KirikiriTools)
- [DeepL API plans](https://support.deepl.com/hc/en-us/articles/360021200939-DeepL-API-plans)
- [DeepL API key guide](https://support.deepl.com/hc/en-us/articles/360020695820-API-key-for-DeepL-API)
- [DeepL for Developers quickstart](https://www.deepl.com/en/developers)

## Malie System / Kami no Yu investigation (2026-12-18)

The supplied `malie.exe` was inspected statically only; it was not launched. Its PE32 metadata identifies x86 and the binary contains a `Malie System` marker and imports `kDays.dll`. The surrounding File Explorer folder is named `Kaminoyu`, suggesting *Kami no Yu*, but this title identification is inferred from the folder name.

### Native VM parser integration

- Integrated 23 non-AssemblyInfo C# source files from [Gertram/MalieScriptEditor MSELib](https://github.com/Gertram/MalieScriptEditor) under `native/KotoBridge.EngineCore/Malie/MseLib/`; the upstream MIT license and notice are preserved.
- KotoBridge's own EngineHost exposes `malie-extract` and `malie-insert`; users do not install or launch MSEditor.
- The adapter extracts dialogue, chapter/speaker context, names and choices from loose EXEC files and EXEC entries in plain LIB/LIBU archives.
- The native parser must pass a byte-identical no-change save before extraction and after reinsertion. CI downloads the upstream test EXEC to a temporary runner directory, modifies one dialogue row, rebuilds and re-parses it, verifies the source hash is unchanged, and deletes the fixture.
- The bounded inventory searches nested data folders without following symlinks.
- The plain LIB/LIBU reader checks container bounds and nested entries. The writer recalculates directory offsets and copies unchanged resource payloads and original gaps/padding into a separate archive, reopens the staged archive, and verifies replacement entries before output.
- Duplicate case-insensitive archive paths and existing output collisions are rejected.
- KotoBridge does not bundle GARbro; its MIT archive readers were used as format research references only. The LIB/LIBU reader/writer here is native KotoBridge code.

### Archive boundary and exact-game status

Plain LIB and Unicode-name LIBU are supported for extracting and rebuilding EXEC entries. Profile-gated encrypted LIBP and LIBU readers are also present for the Kaminoyu Camellia profile; they validate the decrypted header and complete directory structure before accepting an archive, and encrypted writers append changed script payloads while preserving untouched ciphertext. This is still profile-specific support, not proof that the user's exact edition uses the tested layout. Other encryption schemes, including the separate CFI scheme documented by GARbro, are not guessed.

The earlier screenshot showed a 338 MB `MED-120201(B12-09).bin` with a matching `.cue`; this appears to be disc-image media, not proof of a Malie resource archive. The actual `data` contents and archives for the user's target were not supplied. This is a native loose/unencrypted-archive implementation milestone, not confirmation that the user's *Kami no Yu* edition is fully patchable. Real archive and in-game validation remains necessary.

References: [Gertram/MalieScriptEditor](https://github.com/Gertram/MalieScriptEditor), [GARbro Malie archive readers](https://github.com/morkt/GARbro/tree/master/ArcFormats/Malie), [Malie EXEC slot reference](https://github.com/sechsKatze/Malie-EXEC-Binary-Text-Tool), [raavqs/malie-tool](https://github.com/raavqs/malie-tool), and the public [Kaminoyu archive profile in MalieDatPacker](https://github.com/Gertram/MalieDatPacker/blob/master/MalieDatPacker/keys/15.txt).
