-- Immutable local project context revisions. No external credentials or professional signature.
CREATE TABLE IF NOT EXISTS engineering_project_contexts(
 context_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision>0),
 role TEXT NOT NULL, discipline TEXT NOT NULL, stage TEXT NOT NULL,
 substage TEXT NOT NULL, policy_version TEXT NOT NULL, policy_rules_json TEXT NOT NULL,
 reason TEXT NOT NULL, created_at INTEGER NOT NULL,
 UNIQUE(project_id,revision)
);
