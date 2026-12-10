CREATE TABLE IF NOT EXISTS similarity_positions (
    fen TEXT PRIMARY KEY,
    features JSONB CHECK (features IS NULL OR jsonb_typeof(features) = 'object'),
    phase TEXT NOT NULL CHECK (phase IN ('opening', 'midd', 'end')),
    engine_analysis JSONB CHECK (engine_analysis IS NULL OR jsonb_typeof(engine_analysis) = 'object'),
    concept_labels JSONB
);
-- Existing corpora are backfilled by PositionStore.initialize before NOT NULL.
ALTER TABLE similarity_positions ADD COLUMN IF NOT EXISTS
    phase TEXT CHECK (phase IN ('opening', 'midd', 'end'));
ALTER TABLE similarity_positions ADD COLUMN IF NOT EXISTS
    engine_analysis JSONB CHECK (engine_analysis IS NULL OR jsonb_typeof(engine_analysis) = 'object');
ALTER TABLE similarity_positions ADD COLUMN IF NOT EXISTS concept_labels JSONB;
DO $migration$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
        WHERE conrelid='similarity_positions'::regclass
        AND conname='similarity_positions_concept_labels_check') THEN
        ALTER TABLE similarity_positions ADD CONSTRAINT similarity_positions_concept_labels_check
        CHECK (CASE
            WHEN concept_labels IS NULL THEN TRUE
            WHEN jsonb_typeof(concept_labels) IS DISTINCT FROM 'object'
                OR jsonb_typeof(concept_labels->'multi_hot') IS DISTINCT FROM 'array'
                OR jsonb_typeof(concept_labels->'metadata') IS DISTINCT FROM 'object'
                OR jsonb_typeof(concept_labels->'metadata'->'prompt_version') IS DISTINCT FROM 'number'
                THEN FALSE
            ELSE COALESCE(
                concept_labels->'schema_version' = '1'::jsonb
                AND jsonb_array_length(concept_labels->'multi_hot') = 23
                AND concept_labels->'multi_hot' <@ '[0,1]'::jsonb
                AND concept_labels->'metadata' ?& ARRAY['prompt_version','model','source','labeled_at']
                AND (concept_labels->'metadata'->>'prompt_version')::numeric >= 1
                AND trunc((concept_labels->'metadata'->>'prompt_version')::numeric)
                    = (concept_labels->'metadata'->>'prompt_version')::numeric
                AND jsonb_typeof(concept_labels->'metadata'->'source') = 'string'
                AND length(btrim(concept_labels->'metadata'->>'source')) > 0
                AND jsonb_typeof(concept_labels->'metadata'->'labeled_at') = 'string'
                AND length(btrim(concept_labels->'metadata'->>'labeled_at')) > 0
                AND (concept_labels->'metadata'->'model' = 'null'::jsonb
                    OR (jsonb_typeof(concept_labels->'metadata'->'model') = 'string'
                        AND length(btrim(concept_labels->'metadata'->>'model')) > 0)), FALSE)
        END);
    END IF;
END;
$migration$;
CREATE INDEX IF NOT EXISTS similarity_positions_pending
    ON similarity_positions(fen) WHERE features IS NULL;
CREATE INDEX IF NOT EXISTS similarity_positions_engine_pending
    ON similarity_positions(fen) WHERE engine_analysis IS NULL;
