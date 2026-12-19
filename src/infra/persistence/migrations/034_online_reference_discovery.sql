CREATE TABLE IF NOT EXISTS online_reference_discovery(
 receipt_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL,
 query TEXT NOT NULL,
 fetched_at TEXT NOT NULL,
 result_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_online_discovery_project ON online_reference_discovery(project_id,fetched_at);
