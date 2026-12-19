# GARbro Malie format reference notice

KotoBridge's independent Malie CFI block transform and archive-format work were implemented using the published Malie format reference in [GARbro](https://github.com/morkt/GARbro), especially `ArcFormats/Malie/MalieEncryption.cs`, `ArcFormats/Malie/LibScheme.cs`, `ArcFormats/Malie/ArcLIB.cs`, and `ArcFormats/Malie/ArcLIBU.cs`.

The referenced GARbro source files are copyright (C) 2015–2017 morkt and are made available under the MIT License. KotoBridge does not bundle or invoke the GARbro application.

MIT License

Copyright (c) 2015–2017 morkt

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.


## Bundled scheme data

`src/kotobridge/data/malie_schemes.json` contains the per-title Malie encryption schemes (Camellia and CFI key data) extracted from GARbro's `ArcFormats/Resources/Formats.dat`, Copyright (C) morkt and contributors, under the MIT license reproduced above. `scripts/export_garbro_malie_schemes.py` regenerates it. The Camellia lookup tables in `malie_camellia.py` are checked against GARbro's `Camellia.cs` by `tests/test_malie_camellia_reference.py`.
