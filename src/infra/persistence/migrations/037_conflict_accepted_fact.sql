-- Persist the precise reviewed fact identity, not a UI letter or an inference.
ALTER TABLE fact_conflicts ADD COLUMN accepted_fact_id TEXT;
