-- Reader derivatives never enter the fact, BIM, CAD, or retrieval tables.
CREATE TABLE IF NOT EXISTS native_reader_records(
 run_id TEXT NOT NULL REFERENCES extraction_runs(run_id),
 file_version_id TEXT NOT NULL REFERENCES file_versions(file_version_id),
 ordinal INTEGER NOT NULL,
 native_or_derivative_id TEXT NOT NULL,
 record_type TEXT NOT NULL,
 raw_json TEXT NOT NULL,
 derivative_sha256 TEXT NOT NULL,
 PRIMARY KEY(run_id,ordinal)
);
CREATE INDEX IF NOT EXISTS idx_native_reader_version ON native_reader_records(file_version_id,run_id);
