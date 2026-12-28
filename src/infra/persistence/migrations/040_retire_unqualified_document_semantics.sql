-- The original regex method could erase negation and continuation. Preserve
-- every original fact value, source input and method; retire only its
-- automatic validation, never independent or human-certified facts.
UPDATE facts
SET as_of_json=json_set(
    CASE WHEN json_valid(as_of_json) AND json_type(as_of_json)='object' THEN as_of_json
         ELSE json_object('prior_as_of_raw',as_of_json) END,
    '$.retired_automatic_semantic_validation',
    json_object('previous_status','VALIDATED','reason','UNQUALIFIED_REGEX_MODALITY_AND_CONTEXT','method','document_builder.semantic_extract.v2','previous_updated_at',updated_at)),
    status='SUPERSEDED',
    updated_at=CAST(strftime('%s','now') AS INTEGER)
WHERE method_id='document_builder.semantic_extract.v2' AND status='VALIDATED'
AND NOT EXISTS (SELECT 1 FROM fact_conflicts c WHERE c.accepted_fact_id=facts.fact_id AND c.resolution='RESOLVED' AND c.resolved_by IS NOT NULL);
-- Explicit recorded engineer conflict selections retain their status and
-- lineage; the original automated interpretation nonetheless needs audit.
UPDATE facts SET as_of_json=json_set(
    CASE WHEN json_valid(as_of_json) AND json_type(as_of_json)='object' THEN as_of_json
         ELSE json_object('prior_as_of_raw',as_of_json) END,
    '$.legacy_automatic_semantic_review_required',1)
WHERE method_id='document_builder.semantic_extract.v2' AND status='VALIDATED'
AND EXISTS (SELECT 1 FROM fact_conflicts c WHERE c.accepted_fact_id=facts.fact_id AND c.resolution='RESOLVED' AND c.resolved_by IS NOT NULL);
