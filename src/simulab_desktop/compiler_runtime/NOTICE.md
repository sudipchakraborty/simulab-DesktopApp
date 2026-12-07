# Compiler source provenance

The upstream files tracked in `provenance.json` were copied from
`simulab-backend/src` at commit `21f28263086e4d08ca30209b28a1277c8a20c9b6`.
For adapted files, the manifest preserves the original SHA-256 separately from
the current native copy. The source checkout did not contain a LICENSE, COPYING,
NOTICE file, or package license declaration. Retain project ownership and
permission requirements when distributing this application.

`host.mjs` and `esp-core-cache.mjs` are native desktop modules tracked in the
manifest's local files. The private compiler host uses Node built-ins and the
bundled modules. It requires no sibling source checkout or npm install.

Arduino CLI and installed AVR/ESP32 platforms are external tools with their
upstream licenses and notices at the installation locations. The application
uses existing installations or explicitly injected paths. The shared desktop
ESP cache contains only the installed toolchain's generated SDK core archives.
