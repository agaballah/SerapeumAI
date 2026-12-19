-- Installation-local private reuse; intentionally not part of standards search.
CREATE TABLE IF NOT EXISTS private_reuse_events(
 event_id TEXT PRIMARY KEY,
 record_id TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision>0),
 kind TEXT NOT NULL CHECK(kind IN ('QUOTE','OUTCOME')),
 action TEXT NOT NULL CHECK(action IN ('PUBLISHED','REVOKED')),
 payload_json TEXT NOT NULL,
 sources_json TEXT NOT NULL,
 reason TEXT NOT NULL,
 created_at TEXT NOT NULL,
 UNIQUE(record_id,revision)
);
CREATE INDEX IF NOT EXISTS idx_private_reuse_kind ON private_reuse_events(kind,record_id,revision);
