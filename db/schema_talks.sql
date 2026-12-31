-- Past talks (web/talks.py). Only for people who switched it on. Idempotent. Applied by db/apply_schema.py after schema_learning.sql.
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS keep_talks boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS core.talks (
    id          uuid PRIMARY KEY,                                         -- made by the page, so a cut-off first turn still finds its talk
    user_id     uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    title       text NOT NULL CHECK (length(title) BETWEEN 1 AND 80),     -- the first words of the first question
    lang        text NOT NULL DEFAULT 'en' CHECK (length(lang) <= 8),
    started_at  timestamptz NOT NULL DEFAULT now(),
    last_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_talks ON core.talks (user_id, last_at DESC);
CREATE TABLE IF NOT EXISTS core.talk_turns (
    talk_id     uuid NOT NULL REFERENCES core.talks(id) ON DELETE CASCADE,
    n           integer NOT NULL,                                         -- counted by the page
    asked       text NOT NULL,
    answered    text NOT NULL DEFAULT '',
    private     boolean NOT NULL DEFAULT false,                           -- from the Desk: never sent to the AI when the talk goes on
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (talk_id, n)
);
