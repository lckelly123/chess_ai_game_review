CREATE TABLE IF NOT EXISTS similarity_positions (
    fen TEXT PRIMARY KEY,
    features JSONB CHECK (features IS NULL OR jsonb_typeof(features) = 'object')
);
CREATE INDEX IF NOT EXISTS similarity_positions_pending
    ON similarity_positions(fen) WHERE features IS NULL;
