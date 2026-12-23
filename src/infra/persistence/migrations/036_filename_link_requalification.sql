-- Basename equality is discovery, not proof of a representation relationship.
-- Keep historic auto-qualification evidence and leave human decisions intact.
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS filename_link_requalification_history (
    link_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    prior_status TEXT NOT NULL,
    prior_confidence REAL,
    prior_confidence_tier TEXT,
    prior_method_id TEXT,
    prior_validated_at INTEGER,
    reason TEXT NOT NULL,
    recorded_at INTEGER NOT NULL
);
INSERT OR IGNORE INTO filename_link_requalification_history
SELECT link_id, project_id, status, confidence, confidence_tier, method_id, validated_at,
       'Same basename and directory do not establish representation equivalence',
       CAST(strftime('%s','now') AS INTEGER)
FROM links
WHERE link_type='REPRESENTATION_OF' AND from_kind='file_version' AND to_kind='file_version'
  AND method_id='heuristic_exact_basename_v2' AND status='AUTO_VALIDATED'
  AND confidence_tier='AUTO_VALIDATED';
UPDATE links SET status='CANDIDATE', confidence=0.0, confidence_tier='CANDIDATE', validated_at=NULL
WHERE link_type='REPRESENTATION_OF' AND from_kind='file_version' AND to_kind='file_version'
  AND method_id='heuristic_exact_basename_v2' AND status='AUTO_VALIDATED'
  AND confidence_tier='AUTO_VALIDATED';
COMMIT;
