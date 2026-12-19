# Malie System / probable Kami no Yu target

## Static identification

The supplied `malie.exe` was inspected as data only; it was not executed. The PE inspector reports:

- PE32, x86.
- Imported DLLs include `kDays.dll`.
- Embedded string: `Malie System`.
- Detection confidence: `very-high`.

The surrounding folder shown in File Explorer is named `Kaminoyu`, suggesting *Kami no Yu*. This is a probable title identification from the folder name, not a title string extracted from the game resources.

## Native KotoBridge implementation

KotoBridge includes a native Malie VM parser/rebuilder ported from the MIT-licensed [Gertram/MalieScriptEditor MSELib](https://github.com/Gertram/MalieScriptEditor). The integrated source lives at `native/KotoBridge.EngineCore/Malie/MseLib/`; its MIT notice is preserved beside the source. It is compiled into KotoBridge's existing EngineCore and called by the internal EngineHost. Users do not install or launch another Malie tool.

The adapter extracts EXEC scripts from loose files and validated plain or profile-encrypted archives. It scans nested `data/` resources without assuming that every `.dat` or `.bin` file is a Malie archive. Known plain `LIB\0` and `LIBU` signatures are checked under generic resource names. Numbered archive entries such as `exec1.dat` and `exec_01.dat` are also recognized. The Kaminoyu profile is attempted only when the selected game folder is named `Kaminoyu`; a candidate must decrypt to either a LIBP or LIBU signature and pass full structural validation before any entry is accepted. If the profile fails both encrypted LIBP and LIBU header checks, KotoBridge also reads exactly 16 bytes at offset `0x10` and checks whether they decrypt to the known empty root-name field of the standard LIBP index. This is a profile fingerprint only, not archive acceptance; the full header and directory must still pass structural validation. If no named EXEC or readable archive is found, KotoBridge performs a bounded raw-EXEC probe on up to eight small `.dat`/`.bin`/`.exec` candidates (32 MiB per file; 64 MiB combined). It accepts a candidate only when the built-in VM parser completes its byte-identical parse/save validation and exports translatable rows. Larger files remain inventory-only. If extraction still finds no script, the report lists profile-probe results, raw-EXEC probe outcomes, and resource inventory. All probes are read-only.

- loose resources such as `data/system/exec.dat` and `data/exec.dat`;
- nested EXEC entries inside unencrypted `LIB` archives;
- nested EXEC entries inside Unicode-name `LIBU` archives;
- EXEC entries inside encrypted `LIBP` archives when validated with the Kaminoyu Camellia profile (4 KiB payload alignment);
- nested EXEC entries inside encrypted `LIBU` archives when validated with the same Kaminoyu Camellia profile.

The detector searches below the game's `data/` directory as well as common root locations. The recursive inventory is bounded to 32 directory levels and 100,000 files and does not follow symlinks.

It extracts dialogue/narration, chapter and speaker context where available, character names, and choice strings. VM labels/control metadata are skipped. Each translation row gets a stable resource/archive-entry/kind/index locator. The regular KotoBridge translation editor, providers, glossary, placeholder protection, project storage and patch builder are used.

### Archive handling and export validation

The Python-native archive reader understands the plain LIB index (0x30-byte records) and LIBU index (0x50-byte Unicode-name records), including nested directory entries. The encrypted LIBP reader decrypts only the header, directory index and offset table. The encrypted LIBU reader follows the recursive Unicode-name directory tree and decrypts only directory indexes and requested payloads. Both validate archive size, entry count, nesting depth, names, duplicate paths, offsets, payload bounds and path safety.

The built-in Kaminoyu profile uses Camellia with 4096-byte payload alignment. The archive readers also support the separate CFI block transform when exact title-specific key and rotation-key values are supplied. Its game entry is the public `Kaminoyu` record in [MalieDatPacker](https://github.com/Gertram/MalieDatPacker), which identifies the cipher and 52-word expanded key; the values are included as profile data, not as copied implementation code. The block transform is an independent implementation based on the MIT-licensed GARbro format reference; its four lookup tables are checked against fixed reference values to avoid paired encrypt/decrypt mistakes. Notices are in [CAMELLIA-NOTICE.md](../licenses/CAMELLIA-NOTICE.md).

For plain LIB/LIBU, the writer rebuilds the containing archive while preserving original payload ordering and unchanged gaps/padding. For encrypted LIBP, it updates the encrypted index/offset metadata and appends only changed EXEC payloads at 1-KiB-aligned offsets. For encrypted LIBU, it updates only affected Unicode directory index blocks and appends changed EXEC payloads at 16-byte cipher boundaries. Existing encrypted payload ciphertext is copied byte-for-byte, avoiding a full decrypt/re-encrypt pass over huge voice and image assets. Both output types are built in new temporary files, reopened and validated, and never overwrite the source archive.

**Profile boundary:** the built-in Kaminoyu profile is used when the selected game folder is named `Kaminoyu`; a local `kotobridge-malie-profile.json` can provide a custom Camellia or CFI profile for another title. Generic `.dat`/`.bin`/`.libu` files are accepted as encrypted LIBP or LIBU only when the decrypted signature and full directory structure validate. Plain LIB `.sdp` files are inventoried as well. A header that decrypts to LIBP but has a malformed index stops extraction; unrecognized files are left untouched. Other games, other encryption profiles and opaque formats remain unsupported.

### Safety gates

1. The host parses a source EXEC and saves it without edits. Extraction is refused unless the bytes match exactly.
2. Reinsertion verifies every row's source text, row kind, index, and name/choice role against the current EXEC.
3. The rebuilt EXEC is parsed again and must save back to the exact rebuilt bytes before staging.
4. The archive reader validates the container tree; the writer stages a new archive and verifies the rebuilt file before exposing it to the patch builder.
5. The original game folder is not modified during extraction or patch creation. KotoBridge's patch builder packages only the changed loose EXEC or containing archive, and the installer checks the original hash and backs it up.

These checks verify parser and container consistency; they do not prove that a specific game edition accepts a translated result. The exact user's game still needs a real archive round-trip and in-game test.

## Research references

- [Gertram/MalieScriptEditor](https://github.com/Gertram/MalieScriptEditor): MIT-licensed Malie VM parser/rebuilder. Its upstream tests include byte-identical save checks on its own test EXEC sample. KotoBridge preserves its license and notice.
- [morkt/GARbro Malie archive readers](https://github.com/morkt/GARbro/tree/master/ArcFormats/Malie): MIT-licensed format reference for LIB, LIBU, LIBP, nested records and encryption schemes. KotoBridge's readers and writers are separate KotoBridge implementations based on the documented layout; it does not bundle GARbro. See [the GARbro Malie reference notice](../licenses/GARBRO-MALIE-REFERENCE-NOTICE.md) for attribution.
- [Gertram/MalieDatPacker](https://github.com/Gertram/MalieDatPacker): public Kaminoyu Camellia profile data (game name, alignment and expanded key). No implementation code from this AGPL-3.0 project is included.
- [sechsKatze/Malie-EXEC-Binary-Text-Tool](https://github.com/sechsKatze/Malie-EXEC-Binary-Text-Tool): MIT reference for fixed-size UTF-16LE EXEC string slots. It is not used as KotoBridge's writer because its in-place length limit is unsuitable for general English localization.
- [raavqs/malie-tool](https://github.com/raavqs/malie-tool): separate release binary that advertises LIB/LIBP/LIBU handling. KotoBridge does not bundle or invoke it.

## What is still needed for this exact game

The actual `data` directory and archives for the earlier *Kaminoyu* game were not attached to this update. The profile and reader are covered by synthetic archive tests, but this does not prove that the exact installed edition uses the same archive variant or that the translated game will boot. The remaining title-specific verification is:
1. run the profile against the actual `data1.dat` through `data5.dat` and `MED-120201(B12-09).bin` files;
2. confirm which validated archive(s) contain EXEC scripts and capture the file inventory;
3. extract the real EXEC, translate one string, rebuild it, and re-open the encrypted archive;
4. test a translated copy in-game.

Do not replace any original archive or executable during investigation.


### Custom CFI profile

GARbro exposes CFI and Camellia as separate Malie encryption schemes. KotoBridge now implements CFI decryption and its inverse encryption, but CFI key values are game-specific. To use a verified title profile, place this file next to the game's executable:

```json
{
  "name": "Game title",
  "algorithm": "cfi",
  "alignment": 4096,
  "key": "<64 hexadecimal characters>",
  "rotate_key": [305419896, 2596069104, 253635900, 1264216440]
}
```

The values above are placeholders, not a working profile. Do not guess key values. KotoBridge validates the schema and only accepts an archive after its decrypted index and payload ranges pass structural checks. Keep local profile files out of source-control commits and translation patches.

