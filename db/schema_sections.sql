-- Phase 2: user sections (one use case + the user's settings), their runs, provider cache and usage.
-- Idempotent, plain SQL. Applied by db/apply_schema.py after schema_auth.sql.

-- Catalogue of use cases; the application defines the form and provider chain for each key.
CREATE TABLE IF NOT EXISTS core.use_cases (
    key          text PRIMARY KEY,                       -- news, weather, ...
    name         text NOT NULL,
    description  text NOT NULL DEFAULT '',
    enabled      boolean NOT NULL DEFAULT true,
    sort_order   integer NOT NULL DEFAULT 100
);

INSERT INTO core.use_cases (key, name, description, sort_order) VALUES
  ('news',    'News',    'Headlines on the topics you choose, summarised with links to every source.', 10),
  ('weather', 'Weather', 'Current conditions and a 3-day forecast for a place, with practical advice.', 20)
ON CONFLICT (key) DO NOTHING;

CREATE TABLE IF NOT EXISTS core.sections (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id        uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    use_case       text NOT NULL REFERENCES core.use_cases(key),
    title          text NOT NULL,
    settings       jsonb NOT NULL DEFAULT '{}',
    schedule_time  time NOT NULL DEFAULT '07:00',        -- in the owner's time zone
    schedule_days  smallint[] NOT NULL DEFAULT '{0,1,2,3,4,5,6}',  -- 0 = Monday
    channel        text NOT NULL DEFAULT 'app' CHECK (channel IN ('app', 'email')),
    active         boolean NOT NULL DEFAULT true,
    next_run_at    timestamptz,
    last_run_at    timestamptz,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_sections_user ON core.sections (user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_sections_due ON core.sections (next_run_at) WHERE active;

CREATE TABLE IF NOT EXISTS core.section_runs (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    section_id     uuid NOT NULL REFERENCES core.sections(id) ON DELETE CASCADE,
    user_id        uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    trigger        text NOT NULL CHECK (trigger IN ('schedule', 'manual', 'api')),
    status         text NOT NULL DEFAULT 'running'
                   CHECK (status IN ('running', 'succeeded', 'partial', 'failed')),
    provider       text,                                 -- which provider supplied the data
    from_cache     boolean NOT NULL DEFAULT false,
    items_count    integer NOT NULL DEFAULT 0,
    summary_md     text,                                 -- what the user sees
    data           jsonb,                                -- normalised provider data
    llm_model      text,
    tokens_in      integer NOT NULL DEFAULT 0,
    tokens_out     integer NOT NULL DEFAULT 0,
    cost_usd       numeric(10,5) NOT NULL DEFAULT 0,
    warnings       text[] NOT NULL DEFAULT '{}',
    error          text,
    delivered_via  text,                                 -- app, email, outbox
    started_at     timestamptz NOT NULL DEFAULT now(),
    finished_at    timestamptz
);
CREATE INDEX IF NOT EXISTS ix_section_runs_section ON core.section_runs (section_id, started_at DESC);
CREATE INDEX IF NOT EXISTS ix_section_runs_time ON core.section_runs (started_at DESC);

-- Provider responses, reused for a few minutes so identical requests cost one call.
CREATE TABLE IF NOT EXISTS core.provider_cache (
    cache_key   text PRIMARY KEY,
    provider    text NOT NULL,
    payload     jsonb NOT NULL,
    fetched_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_provider_cache_expiry ON core.provider_cache (expires_at);

-- Calls per provider per UTC day, checked against daily limits before each call.
CREATE TABLE IF NOT EXISTS core.provider_usage (
    provider  text NOT NULL,
    day       date NOT NULL,
    calls     integer NOT NULL DEFAULT 0,
    errors    integer NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, day)
);

-- Team weekly report: an admin's section; team members upload their weekly work file (Excel or CSV) to it.
INSERT INTO core.use_cases (key, name, description, sort_order) VALUES
  ('team_report', 'Team weekly report',
   'Team members upload their weekly work sheet; you get one AI digest of the whole team.', 30)
ON CONFLICT (key) DO NOTHING;

-- One file per member per week per section; a new upload for the same week replaces the old one.
CREATE TABLE IF NOT EXISTS core.team_uploads (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    section_id   uuid NOT NULL REFERENCES core.sections(id) ON DELETE CASCADE,
    uploaded_by  uuid REFERENCES core.users(id) ON DELETE SET NULL,
    member_name  text NOT NULL,
    week_start   date NOT NULL,                          -- Monday of the week the work belongs to
    filename     text NOT NULL,
    sheets       jsonb NOT NULL,                         -- [{"name": ..., "rows": [[cell, ...], ...]}]
    row_count    integer NOT NULL DEFAULT 0,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_team_uploads_member_week
    ON core.team_uploads (section_id, week_start, lower(member_name));

-- Read-only copy of an admin's team report for regular users: shows its latest result on their own schedule.
INSERT INTO core.use_cases (key, name, description, sort_order) VALUES
  ('team_digest', 'Team weekly report',
   'The latest team weekly report, prepared by your admin, on your dashboard and by email.', 31)
ON CONFLICT (key) DO NOTHING;

-- Events near a place (Ticketmaster).
INSERT INTO core.use_cases (key, name, description, sort_order) VALUES
  ('events', 'Events', 'Concerts, sports, theatre and more within a few miles of a place, for the days ahead.', 25)
ON CONFLICT (key) DO NOTHING;

-- Prospect intel brief (Phase 1): 1-page company brief in under 90 seconds.
INSERT INTO core.use_cases (key, name, description, sort_order) VALUES
  ('prospect_brief', 'Prospect intel brief',
   'One-page brief in under 90 seconds: strategy priorities, recent news, pain points, offer and first-line hook.', 15)
ON CONFLICT (key) DO NOTHING;

-- Say it in 30 seconds (Phase 1): turns any deck, email or idea into an elevator pitch <= 30s.
INSERT INTO core.use_cases (key, name, description, sort_order) VALUES
  ('thirty_sec_pitch', 'Say it in 30 seconds',
   'Turns any deck, email or idea into an elevator pitch of 30 seconds or less.', 18)
ON CONFLICT (key) DO NOTHING;

-- Devices that get a notification when a scheduled routine finishes. Tied to the sign-in that turned it on.
CREATE TABLE IF NOT EXISTS core.push_devices (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    session_id   uuid NOT NULL REFERENCES core.auth_tokens(id) ON DELETE CASCADE,
    endpoint     text NOT NULL UNIQUE,                   -- address at the browser maker's push service
    p256dh       text NOT NULL,                          -- the device's public key: messages are encrypted for it
    auth         text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_push_devices_user ON core.push_devices (user_id);
