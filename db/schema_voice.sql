-- What a person's voice is like, as numbers. No recording is kept. Only there when the person asked for it.
-- Idempotent. Applied by db/apply_schema.py after schema_alerts.sql.
CREATE TABLE IF NOT EXISTS core.voice_prints (
    user_id     uuid PRIMARY KEY REFERENCES core.users(id) ON DELETE CASCADE,
    model       text NOT NULL,                           -- numbers from one model mean nothing to another
    numbers     bytea NOT NULL,                          -- 32-bit floats, length 1 when taken together
    created_at  timestamptz NOT NULL DEFAULT now()
);
-- The same voice as it was heard since, while talking: one row for each language. Numbers only, like the above, and gone with it.
CREATE TABLE IF NOT EXISTS core.voice_learned (
    user_id     uuid NOT NULL REFERENCES core.voice_prints(user_id) ON DELETE CASCADE,
    lang        text NOT NULL,
    numbers     bytea NOT NULL,
    times       integer NOT NULL DEFAULT 1,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, lang)
);
