-- The desk, part two: people, meetings, thinking tools and the book. Same separation as schema_desk.sql.
-- Idempotent. Applied by db/apply_schema.py after schema_desk.sql.
CREATE TABLE IF NOT EXISTS desk.contacts (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id      uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    full_name     text NOT NULL,
    email         text NOT NULL DEFAULT '',
    company       text NOT NULL DEFAULT '',
    title         text NOT NULL DEFAULT '',
    notes         text NOT NULL DEFAULT '',
    important     boolean NOT NULL DEFAULT false,       -- tell the person when it goes quiet
    quiet_days    smallint NOT NULL DEFAULT 90 CHECK (quiet_days BETWEEN 7 AND 730),
    birthday      text NOT NULL DEFAULT '' CHECK (birthday ~ '^(|[01][0-9]-[0-3][0-9])$'),  -- MM-DD, no year
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, space_id)
);
CREATE INDEX IF NOT EXISTS ix_contacts_space ON desk.contacts (space_id, lower(full_name));

CREATE TABLE IF NOT EXISTS desk.touches (                -- each time they were in contact
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id    uuid NOT NULL,
    contact_id  uuid NOT NULL,
    on_day      date NOT NULL,
    note        text NOT NULL DEFAULT '',
    FOREIGN KEY (contact_id, space_id) REFERENCES desk.contacts (id, space_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_touches_contact ON desk.touches (contact_id, on_day DESC);

CREATE TABLE IF NOT EXISTS desk.meetings (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id     uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    title        text NOT NULL,
    held_on      date NOT NULL,
    consent      boolean NOT NULL CHECK (consent),       -- everyone agreed to the recording; no transcript without it
    my_name      text NOT NULL DEFAULT '',               -- which speaker is the person
    transcript   text,                                   -- removed after delete_on; the results stay
    delete_on    date NOT NULL DEFAULT current_date + 90,
    stats        jsonb NOT NULL DEFAULT '{}',
    found        jsonb NOT NULL DEFAULT '{}',            -- proposals; nothing is used until the person keeps it
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, space_id)
);
CREATE TABLE IF NOT EXISTS desk.objections (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id     uuid NOT NULL,
    meeting_id   uuid NOT NULL,
    category     text NOT NULL,
    objection    text NOT NULL,
    quote        text NOT NULL,
    response     text NOT NULL DEFAULT '',
    worked       boolean,
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (meeting_id, space_id) REFERENCES desk.meetings (id, space_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS desk.thoughts (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id     uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    tool         text NOT NULL CHECK (tool IN ('contrarian', 'regret', 'stop')),
    question     text NOT NULL,
    answer       text NOT NULL,
    useful       boolean,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS desk.chapters (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id     uuid NOT NULL REFERENCES desk.spaces(id) ON DELETE CASCADE,
    title        text NOT NULL,
    place        integer NOT NULL,
    approved     integer,                                -- the version the person approved
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, space_id)
);
CREATE TABLE IF NOT EXISTS desk.chapter_versions (       -- every version is kept
    chapter_id   uuid NOT NULL,
    space_id     uuid NOT NULL,
    n            integer NOT NULL,
    body         text NOT NULL,
    written_by   text NOT NULL CHECK (written_by IN ('you', 'ai')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chapter_id, n),
    FOREIGN KEY (chapter_id, space_id) REFERENCES desk.chapters (id, space_id) ON DELETE CASCADE
);

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA desk TO personal_ai_desk;

ALTER TABLE desk.contacts ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.contacts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.contacts;
CREATE POLICY open_space ON desk.contacts USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
ALTER TABLE desk.touches ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.touches FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.touches;
CREATE POLICY open_space ON desk.touches USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
ALTER TABLE desk.meetings ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.meetings FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.meetings;
CREATE POLICY open_space ON desk.meetings USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
ALTER TABLE desk.objections ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.objections FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.objections;
CREATE POLICY open_space ON desk.objections USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
ALTER TABLE desk.thoughts ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.thoughts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.thoughts;
CREATE POLICY open_space ON desk.thoughts USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
ALTER TABLE desk.chapters ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.chapters FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.chapters;
CREATE POLICY open_space ON desk.chapters USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
ALTER TABLE desk.chapter_versions ENABLE ROW LEVEL SECURITY;  ALTER TABLE desk.chapter_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS open_space ON desk.chapter_versions;
CREATE POLICY open_space ON desk.chapter_versions USING (
    space_id = ANY (string_to_array(nullif(current_setting('app.spaces', true), ''), ',')::uuid[])
    AND space_id IN (SELECT id FROM desk.spaces));
