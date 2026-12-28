-- Append-only second-pass source evidence. Independent of project facts and
-- original extraction_runs/native_reader_records; original run never mutated.
CREATE TABLE IF NOT EXISTS source_recovery_receipts (
    receipt_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    file_version_id TEXT NOT NULL REFERENCES file_versions(file_version_id),
    extraction_run_id TEXT NOT NULL REFERENCES extraction_runs(run_id),
    source_sha256 TEXT NOT NULL,
    page_no INTEGER NOT NULL CHECK(page_no>=0),
    kind TEXT NOT NULL CHECK(kind IN ('ASSESSMENT','DISPOSITION')),
    input_sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_source_recovery_version ON source_recovery_receipts(project_id,file_version_id,extraction_run_id,page_no,created_at);
