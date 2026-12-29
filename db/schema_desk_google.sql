-- The desk, part five: a Google account connected with Google's own Allow page, for the inbox and the calendar.
-- Idempotent. Applied by db/apply_schema.py after schema_desk_mail.sql.
CREATE TABLE IF NOT EXISTS desk.google (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id    uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    email       text NOT NULL,
    secret      text NOT NULL,                  -- Google's refresh token, encrypted with MAIL_KEY, which is not in the database
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, space_id),
    UNIQUE (space_id, email)
);
GRANT SELECT, INSERT, UPDATE, DELETE ON desk.google TO personal_ai_desk;
ALTER TABLE desk.google ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.google FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.google;
CREATE POLICY open_space ON desk.google USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));

-- An inbox or calendar that is read through it. They go when it goes.
ALTER TABLE desk.mailboxes ADD COLUMN IF NOT EXISTS google_id uuid;
ALTER TABLE desk.calendars ADD COLUMN IF NOT EXISTS google_id uuid;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'mailboxes_google_fk') THEN
        ALTER TABLE desk.mailboxes ADD CONSTRAINT mailboxes_google_fk FOREIGN KEY (google_id, space_id) REFERENCES desk.google (id, space_id) ON DELETE CASCADE;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'calendars_google_fk') THEN
        ALTER TABLE desk.calendars ADD CONSTRAINT calendars_google_fk FOREIGN KEY (google_id, space_id) REFERENCES desk.google (id, space_id) ON DELETE CASCADE;
    END IF;
END $$;
