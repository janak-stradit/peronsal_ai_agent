-- Skills a person made by talking: a name, a few steps from a fixed list, and how to answer. Never code.
-- Idempotent. Applied by db/apply_schema.py after schema_voice.sql.
CREATE TABLE IF NOT EXISTS core.skills (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    name        text NOT NULL CHECK (length(name) BETWEEN 2 AND 60),
    steps       jsonb NOT NULL,                          -- [{"do": "search", "about": "news about {it}"}]
    answer      text NOT NULL DEFAULT '',                -- how the person wants the answer, in their words
    created_at  timestamptz NOT NULL DEFAULT now(),
    used_at     timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_skills_name ON core.skills (user_id, lower(name));
