-- StradIT Chief of Staff. Idempotent. Applied by: python -m stradit.cli setup
CREATE TABLE IF NOT EXISTS people (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name           text NOT NULL,
    email          text NOT NULL,
    role           text NOT NULL CHECK (role IN ('ceo', 'chief', 'leader')),
    team           text NOT NULL DEFAULT '',
    active         boolean NOT NULL DEFAULT true,
    password_hash  text,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_people_email ON people (lower(email));

CREATE TABLE IF NOT EXISTS tokens (                          -- only the SHA-256 is stored
    token_hash  text PRIMARY KEY,
    person_id   uuid NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    purpose     text NOT NULL CHECK (purpose IN ('session', 'password')),
    expires_at  timestamptz NOT NULL
);

-- One row: the stop switch, and which kinds the Chief of Staff may approve alone.
CREATE TABLE IF NOT EXISTS rules (
    one           boolean PRIMARY KEY DEFAULT true CHECK (one),
    stopped       boolean NOT NULL DEFAULT false,
    chief_kinds   text[] NOT NULL DEFAULT ARRAY['meeting']
);
INSERT INTO rules DEFAULT VALUES ON CONFLICT DO NOTHING;

-- Everything that would leave the company or change something waits here for a yes.
CREATE TABLE IF NOT EXISTS actions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind          text NOT NULL CHECK (kind IN ('email', 'meeting', 'post')),
    to_whom       text NOT NULL,
    happens_at    text NOT NULL DEFAULT '',                  -- meetings: 2027-01-05T10:30
    title         text NOT NULL,
    body          text NOT NULL,
    private       boolean NOT NULL DEFAULT false,            -- only the CEO and whoever prepared it
    prepared_by   uuid NOT NULL REFERENCES people(id),
    status        text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'approved', 'sending', 'done', 'failed', 'rejected')),
    content_key   text NOT NULL,
    approved_key  text,                                      -- the exact content that got the yes
    approved_by   uuid REFERENCES people(id),
    approved_at   timestamptz,
    note          text NOT NULL DEFAULT '',                  -- why it was turned down, or how it went
    created_at    timestamptz NOT NULL DEFAULT now(),
    CHECK (status NOT IN ('approved', 'sending', 'done', 'failed')
           OR (approved_key IS NOT NULL AND approved_key = content_key AND approved_by IS NOT NULL AND approved_at IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_actions_once ON actions (content_key) WHERE status <> 'rejected';

CREATE TABLE IF NOT EXISTS activity (                        -- append-only; never holds what a message says
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    who        text NOT NULL,
    what       text NOT NULL,
    action_id  uuid
);
CREATE OR REPLACE RULE activity_no_update AS ON UPDATE TO activity DO INSTEAD NOTHING;
CREATE OR REPLACE RULE activity_no_delete AS ON DELETE TO activity DO INSTEAD NOTHING;

-- The CEO's mail and meetings. From practice data now, from Microsoft 365 later.
ALTER TABLE rules ADD COLUMN IF NOT EXISTS chief_inbox boolean NOT NULL DEFAULT false;   -- may the Chief of Staff see them?
CREATE TABLE IF NOT EXISTS mails (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner        uuid NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    outside_id   text NOT NULL,                              -- its id where it came from
    from_name    text NOT NULL DEFAULT '',
    from_email   text NOT NULL,
    subject      text NOT NULL DEFAULT '',
    body         text NOT NULL DEFAULT '',
    received_at  timestamptz NOT NULL,
    unread       boolean NOT NULL DEFAULT true,
    private      boolean NOT NULL DEFAULT false,             -- never for the Chief of Staff
    pile         text NOT NULL DEFAULT '' CHECK (pile IN ('', 'you', 'team', 'read')),   -- where a person moved it
    done_at      timestamptz,
    UNIQUE (owner, outside_id)
);
CREATE INDEX IF NOT EXISTS ix_mails_open ON mails (owner, received_at DESC) WHERE done_at IS NULL;
CREATE TABLE IF NOT EXISTS meetings (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner      uuid NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    title      text NOT NULL,
    starts_at  timestamptz NOT NULL,
    ends_at    timestamptz NOT NULL,
    people     jsonb NOT NULL DEFAULT '[]',
    place      text NOT NULL DEFAULT '',
    private    boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS ix_meetings_day ON meetings (owner, starts_at);
ALTER TABLE actions ADD COLUMN IF NOT EXISTS mail_id uuid REFERENCES mails(id) ON DELETE SET NULL;   -- the mail it answers

-- PostgreSQL itself decides who sees which action: see scope() in store.py.
ALTER TABLE actions ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE ON actions TO stradit_staff_scope;
GRANT SELECT (id, name, role) ON people TO stradit_staff_scope;
GRANT SELECT (chief_inbox) ON rules TO stradit_staff_scope;
GRANT SELECT, UPDATE ON mails, meetings TO stradit_staff_scope;
ALTER TABLE mails ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS who_sees ON mails;
CREATE POLICY who_sees ON mails FOR ALL TO stradit_staff_scope USING (owner::text = current_setting('app.person', true)
    OR (current_setting('app.role', true) = 'chief' AND NOT private AND (SELECT chief_inbox FROM rules) AND owner IN (SELECT id FROM people WHERE role = 'ceo')));
ALTER TABLE meetings ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS who_sees ON meetings;
CREATE POLICY who_sees ON meetings FOR ALL TO stradit_staff_scope USING (owner::text = current_setting('app.person', true)
    OR (current_setting('app.role', true) = 'chief' AND NOT private AND (SELECT chief_inbox FROM rules) AND owner IN (SELECT id FROM people WHERE role = 'ceo')));
DROP POLICY IF EXISTS who_sees ON actions;
CREATE POLICY who_sees ON actions FOR ALL TO stradit_staff_scope
    USING (prepared_by::text = current_setting('app.person', true)
           OR current_setting('app.role', true) = 'ceo'
           OR (current_setting('app.role', true) = 'chief' AND NOT private))
    WITH CHECK (prepared_by::text = current_setting('app.person', true)
           OR current_setting('app.role', true) = 'ceo'
           OR (current_setting('app.role', true) = 'chief' AND NOT private));
