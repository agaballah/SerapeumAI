-- Immutable source-version rows separate from interpreted schedule projections.
CREATE TABLE IF NOT EXISTS p6_raw_rows(
 file_version_id TEXT NOT NULL REFERENCES file_versions(file_version_id),
 source_line INTEGER NOT NULL CHECK(source_line>0),
 source_table TEXT NOT NULL,
 run_id TEXT REFERENCES extraction_runs(run_id),
 field_names_json TEXT NOT NULL,
 field_values_json TEXT NOT NULL,
 PRIMARY KEY(file_version_id,source_line)
);
CREATE INDEX IF NOT EXISTS idx_p6_raw_rows_table ON p6_raw_rows(file_version_id,source_table,source_line);
