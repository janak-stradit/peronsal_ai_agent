-- The desk: what the Chief-of-Staff knows, kept apart by space (personal, work, each client, the book).
-- Idempotent. Applied by db/apply_schema.py, which first creates the role personal_ai_desk.
--
-- Separation is enforced here, not only in the application. All access goes through personal_ai/desk/store.py, which
-- switches to the restricted role and names the person and the spaces open for that piece of work. A query that forgets
-- a filter therefore returns nothing from any other space.
CREATE SCHEMA IF NOT EXISTS desk;

CREATE TABLE IF NOT EXISTS desk.spaces (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id    uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('personal', 'work', 'client', 'book')),
    name        text NOT NULL,
    ai_allowed  boolean NOT NULL DEFAULT false,          -- may its contents be sent to the AI model?
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_spaces_name ON desk.spaces (owner_id, lower(name));

CREATE TABLE IF NOT EXISTS desk.memories (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id     uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    kind         text NOT NULL CHECK (kind IN ('preference', 'priority', 'decision', 'person', 'company', 'fact')),
    name         text NOT NULL DEFAULT '',               -- the person or company it is about
    body         text NOT NULL,
    status       text NOT NULL CHECK (status IN ('proposed', 'confirmed', 'replaced')),
    source       text NOT NULL,                          -- in words: "You told me", "You shortened three messages"
    valid_from   timestamptz NOT NULL DEFAULT now(),
    valid_to     timestamptz,
    replaced_by  uuid REFERENCES desk.memories(id) ON DELETE CASCADE,  -- deleting a fact deletes its history
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_memories_space ON desk.memories (space_id, status, kind);

CREATE TABLE IF NOT EXISTS desk.commitments (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id    uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    what        text NOT NULL,
    owed_by     text NOT NULL DEFAULT '',                -- '' = the owner of the space
    other       text NOT NULL DEFAULT '',                -- promised to
    due_on      date,
    status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'dropped')),
    source      text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    closed_at   timestamptz
);
CREATE INDEX IF NOT EXISTS ix_commitments_open ON desk.commitments (space_id, due_on) WHERE status = 'open';

-- Messages to other people. The app never sends them: after approval the person opens them in their own mail and sends.
CREATE TABLE IF NOT EXISTS desk.messages (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id       uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    recipient      text NOT NULL,
    subject        text NOT NULL,
    body           text NOT NULL,
    first_body     text NOT NULL,                        -- as first written, to learn from the edits
    drafted_by     text NOT NULL DEFAULT 'you' CHECK (drafted_by IN ('you', 'ai')),
    status         text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'approved', 'sent', 'rejected')),
    content_key    text NOT NULL,                        -- hash of recipient + subject + body
    approved_key   text,                                 -- the exact content that was approved
    approved_at    timestamptz,
    expires_at     timestamptz,
    sent_at        timestamptz,
    created_at     timestamptz NOT NULL DEFAULT now(),
    CHECK (status NOT IN ('approved', 'sent') OR (approved_key = content_key AND approved_at IS NOT NULL))
);
-- The same message can't be on its way twice.
CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_once ON desk.messages (space_id, content_key) WHERE status <> 'rejected';

-- What the person said about an alert, so it isn't repeated and unwelcome kinds get quieter.
CREATE TABLE IF NOT EXISTS desk.signal_state (
    user_id     uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    key         text NOT NULL,                           -- "mute:<kind>" mutes a whole kind
    kind        text NOT NULL,
    state       text NOT NULL CHECK (state IN ('useful', 'snoozed', 'dismissed', 'muted')),
    until       timestamptz,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS desk.nudges (                 -- at most one "needs you" notification a day
    user_id  uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    day      date NOT NULL,
    PRIMARY KEY (user_id, day)
);

GRANT USAGE ON SCHEMA desk TO personal_ai_desk;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA desk TO personal_ai_desk;

ALTER TABLE desk.spaces       ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.spaces       FORCE ROW LEVEL SECURITY;
ALTER TABLE desk.memories     ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.memories     FORCE ROW LEVEL SECURITY;
ALTER TABLE desk.commitments  ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.commitments  FORCE ROW LEVEL SECURITY;
ALTER TABLE desk.messages     ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.messages     FORCE ROW LEVEL SECURITY;
ALTER TABLE desk.signal_state ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.signal_state FORCE ROW LEVEL SECURITY;
ALTER TABLE desk.nudges       ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.nudges       FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS own ON desk.spaces;
CREATE POLICY own ON desk.spaces USING (owner_id = nullif(current_setting('app.user_id', true), '')::uuid);
DROP POLICY IF EXISTS own ON desk.signal_state;
CREATE POLICY own ON desk.signal_state USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
DROP POLICY IF EXISTS own ON desk.nudges;
CREATE POLICY own ON desk.nudges USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
-- Contents: the space must be open for this piece of work AND belong to the person (desk.spaces applies its own rule).
DROP POLICY IF EXISTS open_space ON desk.memories;
CREATE POLICY open_space ON desk.memories USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
DROP POLICY IF EXISTS open_space ON desk.commitments;
CREATE POLICY open_space ON desk.commitments USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
DROP POLICY IF EXISTS open_space ON desk.messages;
CREATE POLICY open_space ON desk.messages USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));

-- ---------------------------------------------------------------------
-- Operations: automatic retries, no repeated emails, one stop switch, a sign of life from the scheduler.
-- ---------------------------------------------------------------------
ALTER TABLE core.sections ADD COLUMN IF NOT EXISTS retry_at timestamptz;
ALTER TABLE core.sections ADD COLUMN IF NOT EXISTS retry_count smallint NOT NULL DEFAULT 0;
ALTER TABLE core.section_runs ADD COLUMN IF NOT EXISTS retry_of uuid REFERENCES core.section_runs(id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS core.run_emails (             -- one email per run, however often it is retried
    run_id      uuid PRIMARY KEY REFERENCES core.section_runs(id) ON DELETE CASCADE,  -- the first try
    status      text NOT NULL CHECK (status IN ('sending', 'sent', 'failed', 'unknown')),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS core.system_state (
    key         text PRIMARY KEY,                        -- stopped, scheduler
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- Two-step sign-in
CREATE TABLE IF NOT EXISTS core.two_step (
    user_id     uuid PRIMARY KEY REFERENCES core.users(id) ON DELETE CASCADE,
    secret      text NOT NULL,
    enabled_at  timestamptz,                             -- NULL until a first right code
    last_step   bigint NOT NULL DEFAULT 0,               -- a code can't be used twice
    recovery    text[] NOT NULL DEFAULT '{}'             -- hashes of unused recovery codes
);
CREATE TABLE IF NOT EXISTS core.two_step_tickets (       -- password accepted, code still to come
    token_hash  text PRIMARY KEY,
    user_id     uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    expires_at  timestamptz NOT NULL
);
