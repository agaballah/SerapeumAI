-- Preserve source bytes separately from mutable working paths. Existing
-- records remain NULL until their exact bytes can be verified and captured.
ALTER TABLE file_versions ADD COLUMN archive_relpath TEXT;
