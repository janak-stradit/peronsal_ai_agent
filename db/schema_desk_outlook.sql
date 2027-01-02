-- The desk, part six: an Outlook inbox, connected on Microsoft's own page. Its secret is Microsoft's refresh token, encrypted like a mail password.
-- Idempotent. Applied by db/apply_schema.py after schema_desk_google.sql.
ALTER TABLE desk.mailboxes ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'gmail' CHECK (kind IN ('gmail', 'outlook'));
