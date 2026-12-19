# Camellia implementation notices

The Camellia block implementation in `src/kotobridge/engines/malie_camellia.py` is an independent Python port of the Malie-specific Camellia block transform described by the MIT-licensed GARbro project:

- GARbro: https://github.com/morkt/GARbro
- Relevant source: `ArcFormats/Camellia.cs`, `ArcFormats/Malie/MalieEncryption.cs`, and `ArcFormats/Malie/LibScheme.cs`
- GARbro copyright: Copyright (c) 2014-2020 morkt
- GARbro license: MIT

The underlying Camellia algorithm's original implementation notice is reproduced here from GARbro's source:

Copyright (c) 2006 Nippon Telegraph and Telephone Corporation. All rights reserved.

Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:
1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer as the first lines of this file unmodified.
2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY NTT "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL NTT BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

The Kaminoyu profile parameters are data transcribed from the public profile in https://github.com/Gertram/MalieDatPacker. No implementation code from that repository is included.
