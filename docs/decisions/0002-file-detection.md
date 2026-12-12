# ADR-0002: Content-based file detection

**Status:** Accepted — 2026-12-11

## Context
The PRD requires detecting the actual type from content and rejecting mismatches, unsupported, encrypted and corrupt files. `libmagic` adds a system dependency and reports all OOXML formats as `application/zip`.

## Decision
A small pure-Python detector:
1. `%PDF-` header → PDF; check for encryption (`/Encrypt`) during extraction.
2. `PK\x03\x04` → ZIP. Open with guards (max entries, max total uncompressed size, max compression ratio). Read `[Content_Types].xml` to tell DOCX/PPTX/XLSX apart. Reject macro-enabled types and `vbaProject.bin`. Reject other ZIPs.
3. `D0 CF 11 E0` (OLE2) → legacy Office or encrypted OOXML → rejected as unsupported/encrypted.
4. Otherwise text candidate: must decode as UTF-8 (BOM allowed) or a configured fallback, contain no NUL bytes, and have a low control-character ratio. Then the declared extension picks among TXT / Markdown / CSV. CSV must parse with a consistent column count across the sample.
5. Detected format must be consistent with the extension's allowed set; client `Content-Type` is recorded but never trusted. A mismatch is rejected with `FORMAT_MISMATCH`.

## Consequences
Detection is fully testable with synthetic bytes. Adding a format means adding a signature rule and an extractor registration.
