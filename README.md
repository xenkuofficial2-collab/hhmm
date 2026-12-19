# KotoBridge

**A standalone visual-novel translation and English patching studio.** KotoBridge identifies game script formats, extracts dialogue and character names, translates and reviews every line, reinserts text with the matching engine parser, and creates delta-only game patches.

KotoBridge has its own application, translation workflow, project format, engine host, and patch installer. **Engine parsers are built into KotoBridge. There is no separate VNTextPatch installation, executable, or runtime download.**

KotoBridge edits game files and scripts. It is not an on-screen OCR translator.

> Development build 0.3.17. Engine-format detection is not a promise that every game edition is compatible: packed, encrypted, modified, or unusual titles may need format-specific validation.

## What it does

- Detects known game layouts and script formats, and asks you to choose when file extensions are ambiguous.
- Uses GARbro's compiled archive readers in supported engine project flows as well as the archive browser. Malie project creation now checks GARbro-readable archives for EXEC resources and validates extracted content with the built-in Malie VM parser.
- Extracts dialogue, narration, choices, character names, and selected UI strings into a searchable translation table.
- Preserves source paths, stable entry identifiers, speaker context, placeholders, markup, and engine-specific serialization.
- Translates in batches with nearby dialogue context, glossary/style notes, and local SQLite translation memory.
- Supports the official DeepL API and optional offline Argos Translate. KotoBridge does not bundle, launch, or connect to a local model server.
- Saves projects locally and exports a separate translated copy for testing.
- Builds installable ZIP patches from only the changed script/data files. Unchanged images, music, voice, movies, and other game assets are not staged or packaged.
- Verifies original-game hashes before applying a patch, creates backups, rejects unsafe paths and executable payloads, and attempts rollback if installation fails.
- Exports a data-only `.kbpatch` for sharing translation work between KotoBridge projects. A `.kbpatch` is not an installable game patch.

## Built-in engine support

The parsers below are included in KotoBridge's native EngineCore library. The core includes the upstream engine-specific disassemblers, serializers, and reinsertion routines with KotoBridge integration and safety changes. It is not invoked as another program.

| Engine | Built-in formats |
|---|---|
| AdvHD | `.ws2` |
| ArcGameEngine | `.bin` |
| Artemis | `.asb`, `.ast`, `.art`; explicit text mode for selected `.txt` files |
| Buriko General Interpreter / Ethornell | `.bgi` |
| CatSystem2 | `.cst` |
| Cyberworks C,system | `.a0` |
| KaGuYa | `message.dat` |
| KiriKiri / KAG | loose `.ks`, `.soc`, selected `.txt`, and standard unencrypted XP3 `.ks` entries |
| KiriKiri TJS | `.tjs` source and compiled scripts, selected internally by the file signature |
| Majiro | `.mjo` |
| Musica | `.sc` |
| Mware | `.nut` |
| Propeller / Stuff Script | `.msc` |
| Qlie | `.s` |
| RealLive | `.txt` |
| Ren'Py | `.rpy` source and extracted string tables |
| ShSystem | `.hst` |
| Silky's / AI6WIN | `.map`, `.mes` |
| Softpal | `script.src`, with its companion data files |
| SystemNNN | `.nnn`, `.spt` |
| TmrHiroAdvSystem | `.srp`, selected `.txt` scripts |
| Whale | `.txt` |
| YU-RIS | indexed YU-RIS script folders using `yst_list.ybn` |
| Malie System | loose EXEC, native plain/profile-encrypted LIB/LIBU, plus GARbro-readable archive entries when the built-in Malie VM parser validates them; dialogue, narration, names, choices and available speaker/chapter context |

KotoBridge also has native adapters for RPG Maker MV/MZ JSON data, loose TyranoScript scenario files, loose and standard unencrypted XP3 KAG scripts, and CSV/JSON string tables. These formats share the same translation editor and patch installer.

### Engine selection and format ambiguity

Some formats share extensions. A `.txt` file can belong to RealLive, Whale, TmrHiro, KiriKiri, or Artemis; `.bin` files are not automatically assumed to be ArcGameEngine data. KotoBridge presents the applicable built-in choices instead of guessing. KiriKiri TJS uses its own signature check to distinguish source from compiled scripts.

A format being recognized does not mean every title built with it is supported without adjustment. KotoBridge supports standard XP3 archives with plain or zlib-compressed indexes and plain or zlib-compressed segments when KAG `.ks` scripts are present. Encrypted XP3 entries, continuation-index chains, executable-embedded XP3 files, and game-specific scrambling still need individual investigation. KotoBridge will not silently rewrite an unknown archive.

### Current archive and game-layout boundaries

The engine table describes built-in parser integration. It does not claim that every title, edition, archive variant, or encoding has passed a real-game test. These are the main limits to keep in mind:

| Engine / adapter | Current boundary |
|---|---|
| Malie System | Loose EXEC and plain LIB/LIBU/SDP are supported. Encrypted LIBP/LIBU support includes built-in Kaminoyu Camellia plus local per-game Camellia/CFI profiles; only validated directory indexes are accepted. MGF and DZI image assets are not yet handled by the translation editor. |
| KiriKiri / KAG | Loose `.ks`, `.soc`, and TJS parsing is built in. Standard unencrypted XP3 archives with `.ks` scenario entries can be extracted and rebuilt. Encrypted entries, continuation-index chains, and game-specific scrambling are not included. |
| TyranoScript | The separate project adapter handles loose `data/scenario/*.ks` files. Packed `app.asar` projects are not supported by that adapter. |
| Ren'Py | Loose `.rpy` source and available extracted string tables are supported. Compiled-only `.rpyc` decompilation and `.rpa` archive rebuilding are not included. |
| YU-RIS | Indexed scripts selected through `yst_list.ybn` are supported. Additional YPF archive workflows remain future work. |
| RPG Maker | The separate adapter targets MV/MZ JSON data. XP, VX, and VX Ace Ruby Marshal / archive workflows are not included. |
| Other EngineCore parsers | Parser integration is present for the formats in the table, but each title still needs representative extraction/reinsertion validation before its compatibility can be treated as confirmed. |

### What is built in

- `native/KotoBridge.EngineCore/`: the integrated parser, disassembler, and reinsertion source.
- `native/KotoBridge.EngineHost/`: the small internal host used by the Python application.
- The Windows build publishes the host as a **self-contained** executable and bundles it in the KotoBridge app folder. Users do not install .NET or a separate engine program to run the release build.
- The imported engine code retains its MIT license and attribution in [UPSTREAM-NOTICE.md](native/KotoBridge.EngineCore/UPSTREAM-NOTICE.md) and [UPSTREAM-LICENSE.txt](native/KotoBridge.EngineCore/UPSTREAM-LICENSE.txt).

The upstream project used as a source reference is [VNTextPatch-net8](https://github.com/rafael-vasconcellos/VNTextPatch-net8). Its parsers were integrated into KotoBridge's EngineCore; KotoBridge does not run its CLI or require its release downloads. KotoBridge's GUI, translation services, JSONL project bridge, app packaging, and safe delta patch installer are maintained here.

## Malie System

KotoBridge has a **built-in Malie VM EXEC parser and rebuilder** in `native/KotoBridge.EngineCore/Malie/MseLib`, compiled into the self-contained Windows engine host. It extracts dialogue, chapter/speaker context, character names and choices from loose EXEC files and EXEC entries inside plain or profile-encrypted LIB/LIBU containers. It recognises GARbro's `.sdp` alias for plain LIB archives. During Malie project creation, KotoBridge now also tries the bundled GARbro readers for archive candidates not handled by its native Malie readers. Named EXEC entries are preferred; only a small, size-limited set of opaque `.dat`/`.bin`/`.exec` entries is probed, and the Malie VM parser must return translatable rows before an entry is accepted. The parser is integrated from the MIT-licensed [MalieScriptEditor MSELib](https://github.com/Gertram/MalieScriptEditor), with attribution and license preserved in the source tree. The native archive code supports Camellia and CFI block transforms; the built-in Kaminoyu Camellia profile is available, and other game-specific profiles can be supplied locally. No separate Malie editor/runtime is required.

When no named EXEC or readable archive is found, KotoBridge also tries up to eight small opaque `.dat`/`.bin`/`.exec` candidates (32 MiB per file; 64 MiB combined) as raw EXEC. If a game profile fails the encrypted LIBP/LIBU header check, KotoBridge also reports a read-only 16-byte fingerprint against the standard LIBP empty-root index marker at offset `0x10`. A candidate is accepted only if the built-in VM parser parses it, round-trips it byte-for-byte, and exports translatable rows. Large archives remain inventory-only. The Malie host refuses to extract an EXEC unless parsing it and saving it without changes produces byte-for-byte identical output. Reinserted EXEC files must also parse and save byte-identically before they are staged. The detector searches nested data folders with depth/file-count limits and does not follow symlinks. The archive readers validate names, duplicate paths, entry counts, offsets, nesting and file bounds. The plain archive writer rebuilds to a unique temporary file and validates it. The encrypted LIBP and LIBU writers update only affected encrypted metadata and append changed EXEC payloads while preserving original untouched payload ciphertext; each output is reopened and verified before staging. The original game files are not modified during extraction or patch creation.

**Current boundary:** encrypted LIBP/LIBU archives are only opened with a matching profile and only after the decrypted header, index, offset table/directory records, and payload ranges validate. KotoBridge includes Kaminoyu's Camellia profile and supports local `kotobridge-malie-profile.json` configuration for additional Camellia or CFI schemes. CFI profiles require exact title-specific key and rotation-key data; KotoBridge never guesses these values. GARbro's MGF and DZI image formats are not script formats and are not included in this translation adapter yet. For encrypted patch output, only affected metadata and changed EXEC payloads are rewritten; untouched encrypted payload bytes are copied unchanged. The exact Kaminoyu archives and a translated build still need real-game validation. See [the Malie implementation notes](docs/malie-kaminoyu.md), the [GARbro compatibility map](docs/garbro-malie-compatibility.md), [the Camellia notice](licenses/CAMELLIA-NOTICE.md), and [the GARbro Malie reference notice](licenses/GARBRO-MALIE-REFERENCE-NOTICE.md).

### Custom encrypted Malie profiles

For another Malie title with a known GARbro scheme, put `kotobridge-malie-profile.json` beside the game executable. The key data must come from a verified profile for that exact title; the example values below are placeholders and will not decrypt a real game.

```json
{
  "name": "Game title",
  "algorithm": "cfi",
  "alignment": 4096,
  "key": "<64 hexadecimal characters>",
  "rotate_key": [305419896, 2596069104, 253635900, 1264216440]
}
```

For Camellia, set `"algorithm": "camellia"` and provide `"key"` as 52 unsigned 32-bit expanded-key values. Candidate archives are accepted only after the decrypted LIBP/LIBU structure validates. Keep this local profile out of source-control commits and translation patches.

## GARbro archive support

KotoBridge now bundles an out-of-process GARbro archive host built from the pinned MIT-licensed upstream source. It loads GARbro's `GameRes` and `ArcFormats` reader catalogue, so archive detection and directory parsing come from GARbro rather than a small hand-maintained signature table. The in-app **Browse archive contents** view can open a supported archive, show its validated format and internal entries, filter entry names, select likely script files, and extract selected entries without unpacking the entire archive.

The folder **Inspect archive formats** view remains a lightweight metadata scanner. Double-click a candidate to open it with the real GARbro readers. The searchable source-module catalogue is an inventory of upstream code, not a count of active runtime readers.

Archive support and script-engine support are separate: GARbro supplies archive/resource readers; KotoBridge's own adapters parse dialogue and perform translation. The Malie project path now automatically uses GARbro as a fallback reader, but automatic GARbro routing is not yet connected to every other engine adapter. GARbro-only Malie archive entries can be translated in the editor, but their game-patch export remains disabled until a matching KotoBridge writer is validated.

GARbro reports whether an archive format has a writer, but that is not a guarantee that a particular archive can be safely repacked. Read-only formats remain read-only, and formats marked writable still require round-trip testing before KotoBridge enables translated archive rebuilding. Encrypted formats may also require a title-specific scheme or credentials. The optional GARbro helper targets .NET Framework 4.8; Windows systems without that framework runtime need it installed. See [the GARbro runtime integration note](docs/garbro-runtime-integration.md), [the source inventory note](docs/garbro-archive-inspector.md), and [the upstream notice](licenses/GARBRO-RUNTIME-NOTICE.md).

## Translation providers

### DeepL API

KotoBridge supports the official DeepL API. API keys are stored through the operating system credential store when available; Developer-key usage is checked before requests and capped to avoid unexpected paid usage.

### Argos Translate

Argos is an optional offline translation provider:

```powershell
pip install -e ".[local-argos]"
```

Install a suitable language pair using Argos Translate. Quality and language coverage depend on the selected model.

### DeepL API free allowance

KotoBridge supports existing legacy API Free keys ending in `:fx` through `https://api-free.deepl.com`, and newer API Developer keys through `https://api.deepl.com`. For an unmarked Developer key, KotoBridge checks DeepL's `/v2/usage` response, blocks accounts reporting a higher-than-free tier limit, and applies its own hard stop at 1,000,000 source characters. If usage cannot be verified, it refuses to send the key. Developer allowance is one-time and does not reset.

KotoBridge does not claim that unofficial public translation proxies are unlimited or guaranteed. Local translation is the no-per-character-fee option when the model and compute are already available.

## Run from source on Windows

Requirements for a source/developer build: Python 3.10+ and the .NET 10 SDK. The published Windows release bundles its native engine runtime, so end users do not need those development tools.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
dotnet publish native/KotoBridge.EngineHost/KotoBridge.EngineHost.csproj --configuration Release --runtime win-x64 --self-contained true --output native/KotoBridge.EngineHost/bin/Release/net10.0/win-x64/publish
python -m kotobridge
```

Run the test suite:

```powershell
python -m pip install pytest
python -m pytest -q
```

The GitHub Actions workflow builds EngineCore, runs tests, bundles the native host into the PyInstaller app, and publishes a standalone Windows ZIP.

## Typical workflow

1. Select **Open game folder**. KotoBridge detects the project layout and available built-in script formats.
2. When an extension is ambiguous, choose the engine matching the game. For YU-RIS, select the folder containing its `yst_list.ybn` index.
3. Review extracted strings, speaker names, and file paths. Confirm the parser found dialogue rather than unrelated metadata or code before translating.
4. Select source/target languages and a provider. Add project glossary and style notes for consistent character names and voice.
5. Use **Translate missing**, then review and edit the results. Automatic translation is a draft, not a guarantee of natural localization.
6. Save the project. The `.kotobridge.json` file stores translation work, not the game itself.
7. Use **Export translated copy** for local testing, or **Build installable .zip patch** for a delta-only patch.
8. To install a ZIP patch, use **Patch > Apply installable ZIP patch**, select the matching game folder, and confirm. KotoBridge checks the original file hashes and creates a backup before writing.

## Safety and compatibility

- Opening, extracting, translating, and exporting do not modify the original game folder.
- Patch installation modifies the selected game only after explicit confirmation and complete hash/path validation.
- Protected variables, markup, and engine tokens are checked before text is written back.
- Executables, launchers, and common script-launcher extensions are excluded from installable translation patches. KotoBridge also disables the upstream YU-RIS helper that would otherwise patch the game executable automatically.
- Encrypted or unknown archives are not rewritten by guesswork.
- Do not distribute original game assets or scripts unless you have the rights to do so. Translation patches should include only the changed files needed to apply the translation.
- Never commit game files, private scripts, API keys, or local credentials to this repository.

## Development status

The Python project, extraction bridge, translation editor, and delta patch installer have automated tests. The native C# engine host is built by Windows CI. Integrated parsers still need real-game round-trip testing across representative game editions; unit tests and format detection alone do not establish compatibility for every title.

See [the engine roadmap](docs/engine-roadmap.md), [the format research notes](docs/research.md), and the upstream source attribution files in `native/KotoBridge.EngineCore/`.

## License

KotoBridge application code is MIT-licensed. Integrated upstream engine code retains its MIT attribution and license notice. External translation providers, optional models, and game files remain under their own terms.

## Finding a Malie key (new)

If a Malie game's `data*.dat` files are encrypted with a key KotoBridge does not know, open the game folder and use **Find key from running game…** in the failure dialog (start the game first), or **Find key from memory dump…** (Task Manager → right-click the game → *Create memory dump file*). KotoBridge looks for the expanded Camellia key in memory and only accepts a candidate after it decrypts the header of *your own* archives to LIBP/LIBU. The key is saved as `kotobridge-malie-profile.json` in the game folder; no original game file is modified. Keys for the newer "CFI" Malie variant are not covered by this finder.

## Theme, quality check and command palette (new)

- **Theme:** the nav bar's theme button (or `Ctrl+Shift+D`) cycles System → Light → Dark. The choice is remembered in `~/.kotobridge/ui-settings.json`.
- **Quality check** (`Ctrl+Shift+Q`): finds changed or missing game tags, leftover Japanese/Chinese/Korean, glossary terms that were not used, lines over a character limit, unbalanced brackets and quotes, odd spacing, and lines whose source was translated several different ways (one click makes them consistent). Double-click an issue to jump to the line.
- **Command palette** (`Ctrl+K`): type to run any action. Also `Ctrl+G` (go to line) and `Ctrl+H` (find & replace).
