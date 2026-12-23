-- Project-local diagnostic metadata only. Never stores document/chat contents.
CREATE TABLE IF NOT EXISTS trial_diagnostic_events(
 event_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL,
 session_id TEXT NOT NULL,
 request_id TEXT,
 category TEXT NOT NULL,
 outcome TEXT NOT NULL,
 value REAL,
 unit TEXT,
 created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trial_diag_project ON trial_diagnostic_events(project_id,created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_trial_feedback_once ON trial_diagnostic_events(project_id,request_id)
 WHERE category='feedback';
