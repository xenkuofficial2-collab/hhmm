# Malie VM parser attribution

KotoBridge includes an integrated, modified port of the Malie VM script parser/rebuilder from:

- Project: https://github.com/Gertram/MalieScriptEditor
- Upstream directory: `MSELib/`
- License: MIT; see [MSE-LICENSE.txt](MSE-LICENSE.txt).

The parser is compiled into KotoBridge EngineCore; users do not install or launch MalieScriptEditor separately.

KotoBridge changes include namespace integration, removal of desktop/WPF-only imports, bounded parsing of untrusted EXEC files, a JSONL extraction/reinsertion bridge, source-row checks, and a byte-for-byte parser round-trip gate. The upstream sample executable data is not included in this repository.

The presence of this parser does not guarantee compatibility with every Malie game edition. Archive profiles, encryption, and the exact script version must still be validated against the user's own game files.
