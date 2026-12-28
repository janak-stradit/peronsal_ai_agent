-- The desk, part three: calendars, read from a private link. Same separation as schema_desk.sql.
-- Idempotent. Applied by db/apply_schema.py after schema_desk_more.sql.
CREATE TABLE IF NOT EXISTS desk.calendars (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id    uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    name        text NOT NULL,
    link        text NOT NULL,                  -- a secret: whoever has it can read the calendar. Never shown again or logged
    read_at     timestamptz,                    -- last time it worked
    tried_at    timestamptz,
    problem     text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, space_id),
    UNIQUE (space_id, link)
);
CREATE TABLE IF NOT EXISTS desk.events (         -- a copy of yesterday to two weeks ahead, replaced at each reading
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id    uuid NOT NULL,
    calendar_id uuid NOT NULL,
    uid         text NOT NULL,
    title       text NOT NULL,
    starts_at   timestamptz NOT NULL,
    ends_at     timestamptz NOT NULL,
    all_day     boolean NOT NULL DEFAULT false,
    place       text NOT NULL DEFAULT '',
    people      jsonb NOT NULL DEFAULT '[]',     -- [{name, email}]
    UNIQUE (calendar_id, uid, starts_at),
    FOREIGN KEY (calendar_id, space_id) REFERENCES desk.calendars (id, space_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_events_space ON desk.events (space_id, starts_at);

GRANT SELECT, INSERT, UPDATE, DELETE ON desk.calendars, desk.events TO personal_ai_desk;
ALTER TABLE desk.calendars ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.calendars FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.calendars;
CREATE POLICY open_space ON desk.calendars USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
ALTER TABLE desk.events ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.events;
CREATE POLICY open_space ON desk.events USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
