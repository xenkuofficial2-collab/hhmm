# EngineCore source attribution

KotoBridge includes a modified, integrated port of engine parsers and binary reinsertion utilities from:

- Project: https://github.com/rafael-vasconcellos/VNTextPatch-net8
- Upstream commit: abd6c85a8447e996b57d73d3c35d4b5397d5b115
- License: MIT; see [UPSTREAM-LICENSE.txt](UPSTREAM-LICENSE.txt).

The source is compiled into KotoBridge's own EngineCore library. Users do not install, download, or launch VNTextPatch separately.

KotoBridge-specific changes include namespace integration, explicit format selection for ambiguous extensions, bounded script enumeration, extraction error reporting, and disabling automatic executable modifications. The GUI, translation system, project format, translation memory, providers, and safe patch installer are KotoBridge code maintained in this repository.

Engine support remains format- and game-version-specific. Detection is not equivalent to a successful round-trip test for every title.
