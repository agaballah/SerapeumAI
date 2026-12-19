CREATE TABLE IF NOT EXISTS engineering_procedure_bindings(
 binding_id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL,
 target TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision>0),
 context_json TEXT NOT NULL,
 catalog_sha256 TEXT NOT NULL,
 source_json TEXT NOT NULL,
 reason TEXT NOT NULL,
 created_at INTEGER NOT NULL,
 UNIQUE(project_id,target,revision)
);
CREATE INDEX IF NOT EXISTS idx_procedure_binding_project ON engineering_procedure_bindings(project_id,target,revision);
