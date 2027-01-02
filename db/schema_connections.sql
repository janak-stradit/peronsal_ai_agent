-- Apps a person connected, and what was ordered through them.
-- Idempotent. Applied by db/apply_schema.py after schema_talks.sql.
CREATE TABLE IF NOT EXISTS core.connections (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    app         text NOT NULL,                           -- 'swiggy'
    practice    boolean NOT NULL DEFAULT true,           -- made-up food, and nothing is ordered
    secret      text NOT NULL,                           -- the app's keys for this person, encrypted with MAIL_KEY, which is not in the database
    most        integer NOT NULL DEFAULT 500 CHECK (most BETWEEN 50 AND 1000),   -- the most one order may cost, in rupees
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, app)
);
CREATE TABLE IF NOT EXISTS core.orders (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES core.users(id) ON DELETE CASCADE,
    app         text NOT NULL,
    practice    boolean NOT NULL,
    status      text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'placing', 'placed', 'unsure', 'failed', 'dropped')),
    place       text NOT NULL,                           -- the restaurant
    items       jsonb NOT NULL,                          -- [{"id", "name", "count", "price"}]
    total       numeric(10, 2) NOT NULL,
    address_id  text NOT NULL,                           -- the app's id for it. The address itself is not kept here
    payment     text NOT NULL,
    seen_key    text NOT NULL,                           -- a yes counts only for exactly what was read out
    outside_id  text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    placed_at   timestamptz
);
CREATE INDEX IF NOT EXISTS ix_orders_person ON core.orders (user_id, created_at DESC);
