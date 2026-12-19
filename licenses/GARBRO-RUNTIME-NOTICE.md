# GARbro runtime attribution

KotoBridge's optional archive compatibility host uses the MIT-licensed
[morkt/GARbro](https://github.com/morkt/GARbro) source projects:

- GameRes
- ArcFormats
- their direct Net20 compatibility dependency, where required by the upstream project

The host is built from upstream commit
b09ee4570ccb1daf6ac56710ee8934dc0b8baeb0
and is loaded out-of-process from the KotoBridge desktop application. The
upstream source is not modified by the build. KotoBridge supplies a separate
JSON command wrapper for format cataloguing, archive inspection, and selected
entry extraction.

GARbro copyright: Copyright (c) 2014-2020 morkt.
License: see GARBRO-LICENSE.txt.

Upstream project: https://github.com/morkt/GARbro
Pinned source: https://github.com/morkt/GARbro/tree/b09ee4570ccb1daf6ac56710ee8934dc0b8baeb0
