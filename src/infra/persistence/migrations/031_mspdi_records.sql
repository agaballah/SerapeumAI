CREATE TABLE IF NOT EXISTS mspdi_records(
 run_id TEXT NOT NULL REFERENCES extraction_runs(run_id),
 file_version_id TEXT NOT NULL REFERENCES file_versions(file_version_id),
 ordinal INTEGER NOT NULL,
 record_kind TEXT NOT NULL,
 source_uid TEXT NOT NULL,
 source_kind TEXT NOT NULL,
 raw_json TEXT NOT NULL,
 PRIMARY KEY(run_id,ordinal)
);
CREATE INDEX IF NOT EXISTS idx_mspdi_version ON mspdi_records(file_version_id,run_id,record_kind);
