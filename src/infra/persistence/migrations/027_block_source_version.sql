-- Older blocks remain unbound and require reindexing from archived source.
ALTER TABLE doc_blocks ADD COLUMN file_version_id TEXT;
