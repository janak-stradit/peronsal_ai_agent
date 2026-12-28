-- How often the assistant may interrupt someone. No contents here, only keys and times.
-- Idempotent. Applied by db/apply_schema.py after schema_desk_calendar.sql.
CREATE TABLE IF NOT EXISTS core.alert_settings (
    user_id     uuid PRIMARY KEY REFERENCES core.users(id) ON DELETE CASCADE,
    quiet_from  smallint NOT NULL DEFAULT 20 CHECK (quiet_from BETWEEN 0 AND 23),   -- hours, the person's own time
    quiet_to    smallint NOT NULL DEFAULT 8 CHECK (quiet_to BETWEEN 0 AND 23)       -- the same as quiet_from: never quiet
);
CREATE TABLE IF NOT EXISTS core.interruptions (          -- each notification that went out; the same thing only once
    user_id     uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    key         text NOT NULL,
    day         date NOT NULL,                           -- the person's own day
    sent_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, key)
);
CREATE INDEX IF NOT EXISTS ix_interruptions_day ON core.interruptions (user_id, day);
