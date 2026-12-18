-- Local calculation decisions and tool audits; independent of facts/certification.
CREATE TABLE IF NOT EXISTS engineering_work_runs(
 run_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, query TEXT NOT NULL,
 state TEXT NOT NULL, payload_json TEXT NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS engineering_work_reviews(
 run_id TEXT PRIMARY KEY REFERENCES engineering_work_runs(run_id),
 project_id TEXT NOT NULL, decision TEXT NOT NULL, note TEXT NOT NULL, created_at INTEGER NOT NULL
);
