-- The desk, part four: the person's Gmail inbox, read only. Same separation as schema_desk.sql.
-- Idempotent. Applied by db/apply_schema.py after schema_skills.sql.
CREATE TABLE IF NOT EXISTS desk.mailboxes (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id    uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    email       text NOT NULL,
    secret      text NOT NULL,                  -- the app password, encrypted with MAIL_KEY, which is not in the database
    refused     boolean NOT NULL DEFAULT false, -- Google said no: don't try again until the person asks
    read_at     timestamptz,                    -- last time it worked
    tried_at    timestamptz,
    problem     text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, space_id),
    UNIQUE (space_id, email)
);
CREATE TABLE IF NOT EXISTS desk.mail (           -- who, what about and when. Never the text. Replaced at each reading
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id    uuid NOT NULL,
    mailbox_id  uuid NOT NULL,
    message_id  text NOT NULL DEFAULT '',
    from_name   text NOT NULL DEFAULT '',
    from_email  text NOT NULL DEFAULT '',
    subject     text NOT NULL DEFAULT '',
    sent_at     timestamptz NOT NULL,
    unread      boolean NOT NULL DEFAULT false,
    FOREIGN KEY (mailbox_id, space_id) REFERENCES desk.mailboxes (id, space_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_mail_space ON desk.mail (space_id, sent_at DESC);

GRANT SELECT, INSERT, UPDATE, DELETE ON desk.mailboxes, desk.mail TO personal_ai_desk;
ALTER TABLE desk.mailboxes ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.mailboxes FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.mailboxes;
CREATE POLICY open_space ON desk.mailboxes USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
ALTER TABLE desk.mail ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.mail FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.mail;
CREATE POLICY open_space ON desk.mail USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
