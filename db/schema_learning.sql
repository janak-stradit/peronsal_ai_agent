-- What the assistant learns from talking (web/learning.py). Idempotent. Applied by db/apply_schema.py after schema_clothes.sql.
-- How the person likes to talk. Only after a yes, and the only thing here that goes to the AI ('heard' doesn't: it is put right before).
CREATE TABLE IF NOT EXISTS core.habits (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    kind        text NOT NULL CONSTRAINT habits_kind_check CHECK (kind IN ('length', 'language', 'word', 'heard')),
    says        text NOT NULL DEFAULT '' CHECK (length(says) <= 60),     -- word: what they say; heard: what was written down; else empty
    means       text NOT NULL CHECK (length(means) BETWEEN 1 AND 80),
    created_at  timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE core.habits DROP CONSTRAINT IF EXISTS habits_kind_check;      -- 'heard' came later
ALTER TABLE core.habits ADD CONSTRAINT habits_kind_check CHECK (kind IN ('length', 'language', 'word', 'heard'));
CREATE UNIQUE INDEX IF NOT EXISTS ux_habits ON core.habits (user_id, kind, lower(says));
-- What it couldn't do, and what is searched for again and again. Shown to the person, never sent to the AI.
CREATE TABLE IF NOT EXISTS core.gaps (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('cannot', 'again')),
    key         text NOT NULL CHECK (length(key) BETWEEN 1 AND 160),     -- the same thing in other words has the same key
    about       text NOT NULL CHECK (length(about) BETWEEN 1 AND 160),
    times       integer NOT NULL DEFAULT 1,                              -- again: on how many days
    last_at     timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_gaps ON core.gaps (user_id, kind, key);
-- Earlier versions of a skill, to go back to.
CREATE TABLE IF NOT EXISTS core.skill_versions (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    skill_id    uuid NOT NULL REFERENCES core.skills(id) ON DELETE CASCADE,
    name        text NOT NULL,
    steps       jsonb NOT NULL,
    answer      text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_skill_versions ON core.skill_versions (skill_id, id DESC);
