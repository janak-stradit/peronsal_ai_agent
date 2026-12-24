-- Phase 1: login, roles, sessions, one-time tokens and the user activity log.
-- Idempotent and plain SQL (no PL/pgSQL), like schema.sql. Applied by db/apply_schema.py.

-- ---------------------------------------------------------------------
-- core.users: login columns
-- ---------------------------------------------------------------------
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS password_hash text;     -- NULL until the user sets one
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS role text NOT NULL DEFAULT 'user'
    CHECK (role IN ('user', 'admin'));
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'active'
    CHECK (status IN ('active', 'disabled'));
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS email_verified_at timestamptz;
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS last_login_at timestamptz;
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS advisory_profile text;
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS allowed_use_cases text[];

-- ---------------------------------------------------------------------
-- core.auth_tokens: browser sessions + one-time links (password reset, email verification).
-- Only the SHA-256 of a token is stored; the raw token lives in the cookie or the emailed link.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS core.auth_tokens (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    purpose      text NOT NULL CHECK (purpose IN ('session', 'password_reset', 'email_verify')),
    token_hash   text NOT NULL UNIQUE,
    ip           text,
    user_agent   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    used_at      timestamptz                             -- one-time tokens: when used; sessions: when revoked
);
CREATE INDEX IF NOT EXISTS ix_auth_tokens_user ON core.auth_tokens (user_id, purpose);

-- ---------------------------------------------------------------------
-- core.activity_log: who did what, from where. Append-only.
-- No foreign keys on purpose: entries outlive deleted users (email is kept as a snapshot),
-- and an ON DELETE action would collide with the append-only rules.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS core.activity_log (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at  timestamptz NOT NULL DEFAULT now(),
    user_id      uuid,                                   -- the account the entry is about
    user_email   text,
    actor_id     uuid,                                   -- who did it (differs for admin actions)
    actor_email  text,
    action       text NOT NULL,                          -- login_succeeded, login_failed, user_disabled, ...
    result       text NOT NULL DEFAULT 'success' CHECK (result IN ('success', 'failure')),
    target_type  text,                                   -- user, section, run, ...
    target_id    text,
    ip           text,
    user_agent   text,
    details      jsonb
);
CREATE INDEX IF NOT EXISTS ix_activity_time   ON core.activity_log (occurred_at DESC);
CREATE INDEX IF NOT EXISTS ix_activity_user   ON core.activity_log (user_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS ix_activity_action ON core.activity_log (action, occurred_at DESC);
CREATE INDEX IF NOT EXISTS ix_activity_email  ON core.activity_log (lower(user_email), occurred_at DESC);
CREATE INDEX IF NOT EXISTS ix_activity_ip     ON core.activity_log (ip, occurred_at DESC);

CREATE OR REPLACE RULE activity_log_no_update AS ON UPDATE TO core.activity_log DO INSTEAD NOTHING;
CREATE OR REPLACE RULE activity_log_no_delete AS ON DELETE TO core.activity_log DO INSTEAD NOTHING;
