-- Personal AI Chief-of-Staff - database schema for `personal_ai`
-- Matches "Document 2 - Technical Design", section 3.
-- Idempotent: safe to run more than once.
-- Plain SQL only (no extensions, no PL/pgSQL), so it runs on any PostgreSQL 13+.
-- Optional extras, applied when the server allows them:
--   schema_triggers.sql - updated_at triggers (needs PL/pgSQL)
--   schema_vector.sql   - pgvector embedding columns + HNSW indexes
-- Emails are stored lower-case by the application; unique indexes use lower(email).

CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS brief;
CREATE SCHEMA IF NOT EXISTS people;
CREATE SCHEMA IF NOT EXISTS meet;
CREATE SCHEMA IF NOT EXISTS think;
CREATE SCHEMA IF NOT EXISTS book;
CREATE SCHEMA IF NOT EXISTS ops;

-- =====================================================================
-- core: users, settings, integrations, agent runs, audit, cost
-- =====================================================================
CREATE TABLE IF NOT EXISTS core.users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name     text NOT NULL,
    email         text NOT NULL,
    mobile_e164   text,                                  -- SMS goes ONLY to this number
    timezone      text NOT NULL DEFAULT 'America/New_York',
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_users_email ON core.users (lower(email));

CREATE TABLE IF NOT EXISTS core.settings (
    user_id    uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    key        text NOT NULL,                            -- e.g. digest.time, digest.cadence
    value      jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, key)
);

-- Tokens are NEVER stored here: only a reference to the AWS Secrets Manager entry.
CREATE TABLE IF NOT EXISTS core.integrations (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    provider      text NOT NULL CHECK (provider IN ('google','microsoft','zoom','teams','jira','azure_devops',
                                                   'github','apollo','zoominfo','twilio','aws_sms','weather','news','events')),
    scopes        text[] NOT NULL DEFAULT '{}',
    secret_ref    text,                                  -- Secrets Manager ARN / name
    status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked','error')),
    connected_at  timestamptz NOT NULL DEFAULT now(),
    revoked_at    timestamptz,
    UNIQUE (user_id, provider)
);

CREATE TABLE IF NOT EXISTS core.agent_runs (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       uuid REFERENCES core.users(id) ON DELETE SET NULL,
    agent         text NOT NULL CHECK (agent IN ('orchestrator','briefing','prospect_intel','relationship',
                                                'meeting_intel','thinking_tools','ghostwriter')),
    capability    text NOT NULL,                         -- e.g. market_digest, prospect_brief
    trigger       text NOT NULL CHECK (trigger IN ('schedule','sms','email','app','api')),
    status        text NOT NULL DEFAULT 'running' CHECK (status IN ('running','succeeded','failed','cancelled')),
    input         jsonb,
    output_ref    text,                                  -- table/row or S3 key of the result
    error         text,
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz
);
CREATE INDEX IF NOT EXISTS ix_agent_runs_agent_started ON core.agent_runs (agent, started_at DESC);

-- Append-only audit log (UPDATE/DELETE blocked by trigger below)
CREATE TABLE IF NOT EXISTS core.audit_log (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    actor       text NOT NULL,                           -- agent name, 'user', or 'system'
    run_id      uuid REFERENCES core.agent_runs(id) ON DELETE SET NULL,
    action      text NOT NULL,                           -- tool_call, data_read, draft_created, approved, sent, ...
    target      text,
    details     jsonb
);
CREATE INDEX IF NOT EXISTS ix_audit_log_time ON core.audit_log (occurred_at DESC);

-- Append-only enforcement without PL/pgSQL: UPDATE and DELETE become no-ops.
-- In AWS, also REVOKE UPDATE, DELETE ON core.audit_log FROM the app role.
CREATE OR REPLACE RULE audit_log_no_update AS ON UPDATE TO core.audit_log DO INSTEAD NOTHING;
CREATE OR REPLACE RULE audit_log_no_delete AS ON DELETE TO core.audit_log DO INSTEAD NOTHING;

CREATE TABLE IF NOT EXISTS core.cost_ledger (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id             uuid REFERENCES core.agent_runs(id) ON DELETE SET NULL,
    agent              text NOT NULL,
    model              text NOT NULL,                    -- claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5
    input_tokens       integer NOT NULL DEFAULT 0,
    output_tokens      integer NOT NULL DEFAULT 0,
    cache_read_tokens  integer NOT NULL DEFAULT 0,
    cache_write_tokens integer NOT NULL DEFAULT 0,
    web_searches       integer NOT NULL DEFAULT 0,
    cost_usd           numeric(10,5) NOT NULL DEFAULT 0,
    occurred_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_cost_ledger_agent_time ON core.cost_ledger (agent, occurred_at);

CREATE TABLE IF NOT EXISTS core.budgets (
    agent            text PRIMARY KEY,                   -- or '*' for the overall cap
    monthly_cap_usd  numeric(10,2) NOT NULL,
    alert_pct        integer NOT NULL DEFAULT 80
);

-- =====================================================================
-- brief: digest topics, watchlist, companies, news, digests, prospect briefs
-- =====================================================================
CREATE TABLE IF NOT EXISTS brief.topics (
    id        serial PRIMARY KEY,
    name      text UNIQUE NOT NULL,                      -- WealthTech, FinTech, AI, AWS, Capital Markets
    keywords  text[] NOT NULL DEFAULT '{}',
    active    boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS brief.feeds (
    id          serial PRIMARY KEY,
    name        text UNIQUE NOT NULL,
    url         text UNIQUE NOT NULL,                    -- RSS 2.0 or Atom
    active      boolean NOT NULL DEFAULT true,
    last_fetched_at timestamptz,
    last_status text                                     -- 'ok (N items)' or the error
);

CREATE TABLE IF NOT EXISTS brief.companies (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name         text NOT NULL,
    domain       text,
    ticker       text,
    relationship text NOT NULL DEFAULT 'other'
                 CHECK (relationship IN ('watchlist','competitor','prospect','client','partner','other')),
    notes        text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (name)
);

CREATE TABLE IF NOT EXISTS brief.watchlist (
    id          serial PRIMARY KEY,
    company_id  uuid REFERENCES brief.companies(id) ON DELETE CASCADE,
    term        text,                                    -- free-text watch term if not a company
    added_at    timestamptz NOT NULL DEFAULT now(),
    CHECK (company_id IS NOT NULL OR term IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS brief.news_items (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    url           text UNIQUE NOT NULL,
    source        text,
    title         text NOT NULL,
    published_at  timestamptz,
    summary       text,
    relevance     real,                                  -- Haiku filter score 0..1
    topic_ids     integer[] NOT NULL DEFAULT '{}',
    company_ids   uuid[] NOT NULL DEFAULT '{}',
    fetched_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_news_published ON brief.news_items (published_at DESC);

CREATE TABLE IF NOT EXISTS brief.digests (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind        text NOT NULL CHECK (kind IN ('market_daily','market_weekly','stradit_weekly','weather_local')),
    period_start date NOT NULL,
    period_end   date NOT NULL,
    body_md     text NOT NULL,
    sources     jsonb NOT NULL DEFAULT '[]',             -- [{title,url}]
    run_id      uuid REFERENCES core.agent_runs(id) ON DELETE SET NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS brief.prospect_briefs (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id        uuid REFERENCES brief.companies(id) ON DELETE SET NULL,
    company_name      text NOT NULL,
    strategy_priorities text,
    recent_news       text,
    pain_points       text,
    suggested_offer   text,
    first_line_hook   text,
    uncertainty_notes text,
    sources           jsonb NOT NULL DEFAULT '[]',
    latency_ms        integer,
    run_id            uuid REFERENCES core.agent_runs(id) ON DELETE SET NULL,
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS brief.locations (
    id        serial PRIMARY KEY,
    name      text UNIQUE NOT NULL,                      -- Parlin NJ, Wesley Chapel FL, NYC
    latitude  numeric(9,6) NOT NULL,
    longitude numeric(9,6) NOT NULL,
    timezone  text NOT NULL,
    radius_miles integer NOT NULL DEFAULT 10
);

-- =====================================================================
-- people: contacts, interactions, triggers, occasions, preferences, drafts
-- =====================================================================
CREATE TABLE IF NOT EXISTS people.contacts (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name       text NOT NULL,
    email           text,
    phone_e164      text,
    company_id      uuid REFERENCES brief.companies(id) ON DELETE SET NULL,
    title           text,
    linkedin_url    text,
    segments        text[] NOT NULL DEFAULT '{}',        -- pershing_alumni, prospect, referrer, ...
    relationship_strength smallint CHECK (relationship_strength BETWEEN 1 AND 5),
    last_contact_at timestamptz,
    notes           text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_contacts_email ON people.contacts (lower(email)) WHERE email IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_contacts_last_contact ON people.contacts (last_contact_at);

CREATE TABLE IF NOT EXISTS people.interactions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id  uuid NOT NULL REFERENCES people.contacts(id) ON DELETE CASCADE,
    channel     text NOT NULL CHECK (channel IN ('email','meeting','call','sms','linkedin','event','other')),
    direction   text CHECK (direction IN ('inbound','outbound')),
    occurred_at timestamptz NOT NULL,
    subject     text,                                    -- metadata only; no email bodies stored
    external_id text
);
CREATE INDEX IF NOT EXISTS ix_interactions_contact_time ON people.interactions (contact_id, occurred_at DESC);

CREATE TABLE IF NOT EXISTS people.trigger_events (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id  uuid REFERENCES people.contacts(id) ON DELETE CASCADE,
    company_id  uuid REFERENCES brief.companies(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('job_change','promotion','funding','conference_talk','news','acquisition','other')),
    description text NOT NULL,
    source_url  text,
    detected_at timestamptz NOT NULL DEFAULT now(),
    handled     boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS people.occasions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id  uuid REFERENCES people.contacts(id) ON DELETE CASCADE,   -- NULL = general holiday
    kind        text NOT NULL CHECK (kind IN ('birthday','anniversary','work_anniversary','holiday','other')),
    label       text NOT NULL,
    month       smallint NOT NULL CHECK (month BETWEEN 1 AND 12),
    day         smallint NOT NULL CHECK (day BETWEEN 1 AND 31),
    year        smallint,
    remind_days_before smallint NOT NULL DEFAULT 0,
    notes       text
);

CREATE TABLE IF NOT EXISTS people.preferences (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id  uuid NOT NULL REFERENCES people.contacts(id) ON DELETE CASCADE,
    category    text NOT NULL,                           -- food, sport, family, gift, tone ...
    value       text NOT NULL
);

CREATE TABLE IF NOT EXISTS people.drafts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id  uuid REFERENCES people.contacts(id) ON DELETE SET NULL,
    reason      text NOT NULL,                           -- '90_days', trigger event, occasion
    trigger_event_id uuid REFERENCES people.trigger_events(id) ON DELETE SET NULL,
    occasion_id uuid REFERENCES people.occasions(id) ON DELETE SET NULL,
    channel     text NOT NULL CHECK (channel IN ('email','sms','linkedin')),
    subject     text,
    body        text NOT NULL,
    status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','sent')),
    run_id      uuid REFERENCES core.agent_runs(id) ON DELETE SET NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- =====================================================================
-- meet: SI meetings, transcripts, talk-time, advice, scores, objections, stop-doing
-- =====================================================================
CREATE TABLE IF NOT EXISTS meet.meetings (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title         text NOT NULL,
    meeting_type  text,                                  -- SI weekly, client, board ...
    platform      text CHECK (platform IN ('zoom','teams','upload','other')),
    external_id   text,
    started_at    timestamptz NOT NULL,
    ended_at      timestamptz,
    participants  jsonb NOT NULL DEFAULT '[]',           -- [{name,email,role}]
    consent_noted boolean NOT NULL DEFAULT false,         -- recording-consent recorded
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS meet.transcripts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    meeting_id  uuid NOT NULL REFERENCES meet.meetings(id) ON DELETE CASCADE,
    s3_key      text,                                    -- raw file in S3
    segments    jsonb,                                   -- [{speaker,start_s,end_s,text}]
    retain_until date NOT NULL DEFAULT (current_date + 90),
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS meet.speaker_stats (
    meeting_id     uuid NOT NULL REFERENCES meet.meetings(id) ON DELETE CASCADE,
    speaker        text NOT NULL,
    is_principal   boolean NOT NULL DEFAULT false,
    talk_seconds   integer NOT NULL,
    talk_pct       numeric(5,2) NOT NULL,
    turns          integer NOT NULL,
    avg_turn_seconds numeric(7,2),
    longest_turn_seconds integer,
    words_per_minute numeric(6,1),
    PRIMARY KEY (meeting_id, speaker)
);

CREATE TABLE IF NOT EXISTS meet.advice_log (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    meeting_id  uuid NOT NULL REFERENCES meet.meetings(id) ON DELETE CASCADE,
    audience    text NOT NULL CHECK (audience IN ('team','management','individual')),
    advice      text NOT NULL,
    evidence_quote text,
    timestamp_s integer,
    followed_up boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS meet.contribution_scores (
    meeting_id   uuid PRIMARY KEY REFERENCES meet.meetings(id) ON DELETE CASCADE,
    overall      smallint CHECK (overall BETWEEN 1 AND 10),
    clarity      smallint CHECK (clarity BETWEEN 1 AND 10),
    brevity      smallint CHECK (brevity BETWEEN 1 AND 10),
    tone         smallint CHECK (tone BETWEEN 1 AND 10),
    impact       smallint CHECK (impact BETWEEN 1 AND 10),
    strengths    text,
    improvements text,
    evidence     jsonb NOT NULL DEFAULT '[]',
    run_id       uuid REFERENCES core.agent_runs(id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS meet.objections (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    category    text,                                    -- price, timing, incumbent, risk ...
    objection   text NOT NULL,
    times_heard integer NOT NULL DEFAULT 1,
    first_heard_meeting_id uuid REFERENCES meet.meetings(id) ON DELETE SET NULL,
    last_heard_at timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS meet.objection_responses (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    objection_id uuid NOT NULL REFERENCES meet.objections(id) ON DELETE CASCADE,
    response     text NOT NULL,
    outcome      text CHECK (outcome IN ('worked','partial','failed','unknown')),
    meeting_id   uuid REFERENCES meet.meetings(id) ON DELETE SET NULL,
    is_best      boolean NOT NULL DEFAULT false,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS meet.stop_doing (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    week_start   date NOT NULL,
    task         text NOT NULL,
    recommendation text NOT NULL CHECK (recommendation IN ('drop','delegate','automate')),
    rationale    text,
    est_hours_saved numeric(5,1),
    evidence_meeting_ids uuid[] NOT NULL DEFAULT '{}',
    status       text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','accepted','rejected','done'))
);

-- =====================================================================
-- think: 30-second pitches, contrarian reviews, regret briefs
-- =====================================================================
CREATE TABLE IF NOT EXISTS think.requests (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tool        text NOT NULL CHECK (tool IN ('pitch_30s','contrarian','regret_minimizer')),
    input_text  text,
    input_s3_key text,                                   -- uploaded deck/email
    context     jsonb,                                   -- meeting type, people, topic
    run_id      uuid REFERENCES core.agent_runs(id) ON DELETE SET NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS think.pitches (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    request_id  uuid NOT NULL REFERENCES think.requests(id) ON DELETE CASCADE,
    pitch       text NOT NULL,
    word_count  integer NOT NULL,
    est_seconds integer NOT NULL CHECK (est_seconds <= 30)
);

CREATE TABLE IF NOT EXISTS think.contrarian_reviews (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    request_id    uuid NOT NULL REFERENCES think.requests(id) ON DELETE CASCADE,
    counter_case  text NOT NULL,
    stress_questions text[] NOT NULL DEFAULT '{}',
    weakest_assumptions text[] NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS think.regret_briefs (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    request_id   uuid NOT NULL REFERENCES think.requests(id) ON DELETE CASCADE,
    meeting_type text,
    people       text[],
    topic        text,
    regrets      jsonb NOT NULL DEFAULT '[]',            -- [{regret, source, mitigation}]
    sources      jsonb NOT NULL DEFAULT '[]'
);

-- =====================================================================
-- book (Tier 4 - restricted): voice, outline, chapters, interviews, themes
-- =====================================================================
CREATE TABLE IF NOT EXISTS book.voice_profile (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    version     integer NOT NULL,
    profile     jsonb NOT NULL,                          -- tone, cadence, vocabulary, do/don't
    source_chapter_ids uuid[] NOT NULL DEFAULT '{}',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (version)
);

CREATE TABLE IF NOT EXISTS book.outline (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    chapter_no    integer NOT NULL UNIQUE,
    working_title text NOT NULL,
    purpose       text,
    key_points    text[] NOT NULL DEFAULT '{}',
    themes        text[] NOT NULL DEFAULT '{}',
    status        text NOT NULL DEFAULT 'planned'
                  CHECK (status IN ('planned','interviewing','drafting','in_review','approved')),
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS book.chapters (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    chapter_no   integer NOT NULL UNIQUE REFERENCES book.outline(chapter_no) ON UPDATE CASCADE,
    title        text NOT NULL,
    author_written boolean NOT NULL DEFAULT false,       -- true for the 2 chapters you wrote
    current_version integer NOT NULL DEFAULT 1,
    approved_at  timestamptz,
    approved_version integer,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS book.chapter_versions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    chapter_id  uuid NOT NULL REFERENCES book.chapters(id) ON DELETE CASCADE,
    version     integer NOT NULL,
    body_md     text NOT NULL,
    word_count  integer,
    feedback    text,                                    -- your comments on this version
    created_by  text NOT NULL CHECK (created_by IN ('author','ghostwriter')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (chapter_id, version)
);

CREATE TABLE IF NOT EXISTS book.interviews (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    chapter_no  integer REFERENCES book.outline(chapter_no) ON UPDATE CASCADE,
    session_at  timestamptz NOT NULL DEFAULT now(),
    question    text NOT NULL,
    answer      text,
    answer_audio_s3_key text
);

CREATE TABLE IF NOT EXISTS book.themes (
    id          serial PRIMARY KEY,
    name        text UNIQUE NOT NULL,
    description text,
    chapter_nos integer[] NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS book.consistency_notes (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind        text NOT NULL CHECK (kind IN ('fact','name','date','term','style','contradiction')),
    note        text NOT NULL,
    chapter_nos integer[] NOT NULL DEFAULT '{}',
    resolved    boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- =====================================================================
-- ops: approvals, deliveries, schedules
-- =====================================================================
CREATE TABLE IF NOT EXISTS ops.approvals (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    item_type    text NOT NULL,                          -- people.drafts, book.chapter_versions, ...
    item_id      uuid NOT NULL,
    summary      text,
    status       text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','expired')),
    decided_at   timestamptz,
    decision_note text,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_approvals_pending ON ops.approvals (created_at) WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS ops.deliveries (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    channel      text NOT NULL CHECK (channel IN ('email','sms','app','email_draft')),
    recipient    text NOT NULL,                          -- always the principal (or a draft folder)
    subject      text,
    item_type    text,
    item_id      uuid,
    approval_id  uuid REFERENCES ops.approvals(id) ON DELETE SET NULL,
    provider_message_id text,
    status       text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','sent','failed')),
    error        text,
    sent_at      timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ops.schedules (
    id          serial PRIMARY KEY,
    name        text UNIQUE NOT NULL,                    -- market_digest_daily, weather_morning ...
    agent       text NOT NULL,
    capability  text NOT NULL,
    cron        text NOT NULL,                           -- EventBridge cron expression
    timezone    text NOT NULL DEFAULT 'America/New_York',
    enabled     boolean NOT NULL DEFAULT true,           -- kill switch sets all to false
    last_run_at timestamptz
);



-- =====================================================================
-- Seed reference data (safe to re-run)
-- =====================================================================
INSERT INTO brief.topics (name, keywords) VALUES
  ('WealthTech',      ARRAY['wealthtech','"advisor technology"','"wealth management" platform']),
  ('FinTech',         ARRAY['fintech','payments','"digital banking"']),
  ('AI',              ARRAY['"AI" "wealth management"','"AI" "financial advisors"','"agentic AI" banking']),
  ('AWS',             ARRAY['"AWS" "financial services"','"Amazon Bedrock"','"AWS" bank cloud']),
  ('Capital Markets', ARRAY['"capital markets" technology','clearing custody','broker-dealer'])
ON CONFLICT (name) DO NOTHING;

-- Public feeds verified reachable on 2026-12-15. Google News search feeds for each
-- topic and watchlist name are added at run time by the Briefing agent.
INSERT INTO brief.feeds (name, url) VALUES
  ('Finextra',             'https://www.finextra.com/rss/headlines.aspx'),
  ('AWS News Blog',        'https://aws.amazon.com/blogs/aws/feed/'),
  ('AWS What''s New',      'https://aws.amazon.com/about-aws/whats-new/recent/feed/'),
  ('TechCrunch Fintech',   'https://techcrunch.com/category/fintech/feed/'),
  ('TechCrunch AI',        'https://techcrunch.com/category/artificial-intelligence/feed/'),
  ('WealthManagement.com', 'https://www.wealthmanagement.com/rss.xml'),
  ('SEC press releases',   'https://www.sec.gov/news/pressreleases.rss'),
  ('Traders Magazine',     'https://www.tradersmagazine.com/feed/')
ON CONFLICT (name) DO NOTHING;

INSERT INTO brief.locations (name, latitude, longitude, timezone) VALUES
  ('Parlin, NJ',         40.4626, -74.3093, 'America/New_York'),
  ('Wesley Chapel, FL',  28.2397, -82.3279, 'America/New_York'),
  ('New York City, NY',  40.7128, -74.0060, 'America/New_York')
ON CONFLICT (name) DO NOTHING;

INSERT INTO core.budgets (agent, monthly_cap_usd) VALUES
  ('*', 200), ('briefing', 25), ('prospect_intel', 20), ('relationship', 10),
  ('meeting_intel', 20), ('thinking_tools', 15), ('ghostwriter', 50), ('orchestrator', 5)
ON CONFLICT (agent) DO NOTHING;

INSERT INTO ops.schedules (name, agent, capability, cron) VALUES
  ('market_digest_daily',   'briefing',      'market_digest',   'cron(30 6 ? * MON-FRI *)'),
  ('weather_morning',       'briefing',      'weather_local',   'cron(0 6 * * ? *)'),
  ('weekend_activities',    'briefing',      'local_activities','cron(0 7 ? * FRI-SUN *)'),
  ('stradit_weekly',        'briefing',      'stradit_weekly',  'cron(0 16 ? * FRI *)'),
  ('relationship_radar',    'relationship',  'radar_scan',      'cron(0 7 ? * MON *)'),
  ('occasion_check',        'relationship',  'occasions',       'cron(0 8 * * ? *)'),
  ('objection_library',     'meeting_intel', 'objection_library','cron(0 18 ? * FRI *)'),
  ('stop_doing_weekly',     'meeting_intel', 'stop_doing',      'cron(0 18 ? * FRI *)')
ON CONFLICT (name) DO NOTHING;
