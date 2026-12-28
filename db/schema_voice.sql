-- What a person's voice is like, as numbers. No recording is kept. Only there when the person asked for it.
-- Idempotent. Applied by db/apply_schema.py after schema_alerts.sql.
CREATE TABLE IF NOT EXISTS core.voice_prints (
    user_id     uuid PRIMARY KEY REFERENCES core.users(id) ON DELETE CASCADE,
    model       text NOT NULL,                           -- numbers from one model mean nothing to another
    numbers     bytea NOT NULL,                          -- 32-bit floats, length 1 when taken together
    created_at  timestamptz NOT NULL DEFAULT now()
);
