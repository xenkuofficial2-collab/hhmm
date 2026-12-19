# Malie compatibility map and GARbro reference

KotoBridge uses the MIT-licensed [GARbro](https://github.com/morkt/GARbro) source as a published format reference. The referenced upstream implementation is not bundled, launched, or required at runtime. Existing attribution and license text is kept in [GARBRO-MALIE-REFERENCE-NOTICE.md](../licenses/GARBRO-MALIE-REFERENCE-NOTICE.md).

## Upstream source map

This is a high-level source map, not a claim that every GARbro feature is implemented in KotoBridge.

| GARbro source | Responsibility | KotoBridge status |
| --- | --- | --- |
| `ArcFormats/Malie/ArcLIB.cs` | Plain LIB and encrypted LIBP archive handling | Independent LIB and profile-validated LIBP readers |
| `ArcFormats/Malie/ArcLIBU.cs` | LIBU archive handling | Independent plain and profile-validated encrypted LIBU readers |
| `ArcFormats/Malie/LibScheme.cs` | Camellia/CFI profile abstraction | Independent Camellia/CFI profile support |
| `ArcFormats/Malie/MalieEncryption.cs` | Encrypted-block and stream abstraction | Independent block transforms and archive readers |
| `ArcFormats/Malie/ImageMGF.cs` | MGF image assets | Not part of the script translation adapter |
| `ArcFormats/Malie/ImageDZI.cs` | DZI tiled image assets | Not part of the script translation adapter |

Upstream files can be reviewed in the [GARbro Malie source directory](https://github.com/morkt/GARbro/tree/master/ArcFormats/Malie). The upstream repository declares the MIT license; see its [LICENSE](https://github.com/morkt/GARbro/blob/master/LICENSE).

## KotoBridge validation coverage

The current implementation has separate readers for plain LIB/LIBU, profile-validated encrypted LIBP/LIBU, and a native Malie VM EXEC parser/rebuilder. Its synthetic tests cover archive open/read/rebuild behavior, encrypted metadata validation, profile mismatches, and adapter round trips. Windows CI also builds the native VM host and validates it against a temporary, non-game fixture.

Encrypted archives are accepted only after a supplied profile validates the relevant header and the reader validates the directory and payload ranges. KotoBridge does not guess arbitrary title keys. A successful engine marker check, a filename extension, or a single diagnostic fingerprint is never sufficient to accept an archive.

## Diagnostic interpretation

The failure report separates several checks:

- A LIBP/LIBU header miss means the selected profile did not validate those known encrypted archive layouts.
- The standard LIBP empty-root fingerprint reads one 16-byte block at a fixed offset. A mismatch means only that this particular marker did not match under the selected profile; it is not proof that the file is not Malie and does not identify another format.
- A raw-EXEC candidate skipped by a size limit was not tested by the VM parser.
- The resource inventory records filenames, sizes, and a short leading signature only. It is not arbitrary-container identification.

These checks are intentionally conservative. Unknown containers remain unsupported until a format can be documented and validated using independent, non-game fixtures with full structural and round-trip tests.
