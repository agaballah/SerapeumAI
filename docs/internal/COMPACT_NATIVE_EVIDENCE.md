# EV592 — Lossless compact native PDF source evidence

**Purpose.** The 30 December owner trial stored roughly 2.21 GB of native raw extraction records inside the project database, dominated by PDF vector geometry, positioned text, and authored text operands. These records are source evidence, not disposable OCR images. Reduce their storage without changing original bytes, source record identity, extraction completeness, citations, facts, or the engineer's authority.

## Exact storage contract

The existing project-local SQLite database and `native_reader_records` schema are unchanged. Only the three validated PDF chunk families (`pdf_raw_vector_chunk`, `pdf_raw_text_chunk`, `pdf_authored_text_operand_chunk`) may use compact storage for **newly persisted** chunks. All other families remain plain JSON text. Old databases remain readable; existing rows are not migrated, deleted or rewritten.

SQLite permits the existing `raw_json TEXT NOT NULL` column to hold a BLOB. Small or poorly compressible PDF chunks stay TEXT. A compact BLOB is:

- 10-byte version marker `SERAPDFZ1\0`
- 4-byte unsigned big-endian UTF-8 byte length (maximum 65,536)
- 32-byte SHA-256 of the exact original canonical UTF-8 JSON bytes
- one zlib stream of exactly those original UTF-8 bytes

Only frames saving at least 20% and whose original chunk hash equals the existing `derivative_sha256` are written. Decoder checks the declared size, exact stream completion/no trailing or concatenated data, UTF-8 and bytes SHA. Existing source readers then independently check native record digest, source hash, current extraction run and page manifests as before. This is **not** an alternate fact store or an interpretation. BLOB storage is not a plaintext JSON SQL expression: application connection row factory exposes exact decoded `raw_json` with the regular SQLite Row API. PDF record review queries select that column and validate original payload. An external agent using direct SQLite must use the documented decoder before any JSON interpretation.

## Independent read-only use

From the repository in the app's Python environment (substitute the actual project DB path):

```python
import sqlite3
from pathlib import Path
from src.infra.persistence.native_payload_codec import decode_payload

database = Path(r"PROJECT/.serapeum/serapeum_PROJECT.sqlite3").resolve()
with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as conn:
    for version, run, ordinal, stored, expected in conn.execute("""
        SELECT file_version_id, run_id, ordinal, raw_json, derivative_sha256
        FROM native_reader_records
        WHERE record_type IN (
          'pdf_raw_vector_chunk','pdf_raw_text_chunk','pdf_authored_text_operand_chunk'
        )
        ORDER BY file_version_id, run_id, ordinal
    """):
        raw_json = decode_payload(stored, expected)
        # raw_json is exact original UTF-8 JSON text; retain version/run/ordinal
        # and the original derivative hash when making any read-only export.
```

Do not substitute the physical encoded byte count for source coverage. A query using `typeof(raw_json)` and `length(CAST(raw_json AS BLOB))` reports actual payload storage, not decoded size or accuracy. Do not perform bulk SQL JSON extraction against the compact BLOBs directly. Do not downgrade an application expecting only TEXT without a verified compatible export. Reversibility is demonstrated on a test copy by decoding and restoring exact TEXT; production existing data is not bulk-converted or VACUUMed automatically. A future owner-approved migration must independently verify every record, measure temporary space and preserve all source/decision identities.

## Mounted measured evidence

Same authored three-page PDF, two separate mounted projects; 900 path occurrences total, native positioned text and authored text operands; 51 raw chunk records. Incumbent baseline is actual protected reader and identical application persistence with plain UTF-8 JSON. Candidate is actual protected reader and compact persistence. Source bytes identical. Record type, canonical payload, SHA, page manifest chunk-set SHA and current run-bound exact review independently compared through all three existing source readers.

| Metric | Baseline | Compact |
|---|---:|---:|
| Raw source payload bytes (physical SQLite storage, excludes index overhead) | 1,523,962 | 174,255 |
| Authored chunk records | 51 | 51 (48 compact, 3 TEXT) |
| Total SQLite file after WAL checkpoint | 2,641,920 | 1,277,952 |
| Single mounted extraction elapsed seconds | 3.063 | 2.219 |

Payload reduction 88.57%; SQLite file reduction 51.63% on this fixture only. Single elapsed samples are observations, not a speed qualification. No extrapolation to the user's normal mixed large project or other formats. Exact source text remains visible to the Inspector and the three native source readers, schema and source roles unchanged. Independent direct SQLite reads verify the codec without app row factory; legacy baseline reopened with new application, mixed compact/TEXT reopened after controlled decode of one test record. Existing dense vector fixture verified exact backup/restore and native source review. Compact-byte tamper, wrong SHA, excess decoded length, trailing/truncated stream and wrong family all hold; actual backup refuses corrupted compact evidence. New backups validate compact frames while checking existing SQLite integrity/foreign keys. No original file or fact changes. Three focused codec/measurement tests, two existing native PDF review/backup tests, and six existing backup/recovery, exact structured reuse and Inspector row compatibility tests passed (11 distinct focused tests).

**Remaining release gate:** qualify on the owner's normal mixed project, actual Windows packaged source/restore, storage headroom and failure recovery; complete non-PDF high-volume format evidence assessment, whole-page native recovery and per-page diagnostic/timing. This source change closes no full release gate or broad extension support. No installer or CI was run.
