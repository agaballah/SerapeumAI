CREATE TABLE IF NOT EXISTS derived_page_records(
 record_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL,
 doc_id TEXT NOT NULL,
 file_version_id TEXT NOT NULL REFERENCES file_versions(file_version_id),
 source_sha256 TEXT NOT NULL,
 page_no INTEGER NOT NULL CHECK(page_no>0),
 input_sha256 TEXT NOT NULL,
 model_receipt_json TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('AI_REVIEW_ONLY','AI_PARTIAL_HOLD')),
 result_json TEXT NOT NULL,
 created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_derived_page_source ON derived_page_records(project_id,file_version_id,page_no,created_at);
