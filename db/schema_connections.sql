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
    details     text NOT NULL DEFAULT '',                -- the restaurant, food, price and address id, encrypted (see connections.seal)
    seen_key    text NOT NULL,                           -- a yes counts only for exactly what was read out
    created_at  timestamptz NOT NULL DEFAULT now(),
    placed_at   timestamptz
);
CREATE INDEX IF NOT EXISTS ix_orders_person ON core.orders (user_id, created_at DESC);
-- Earlier these were readable columns. They go once every order is encrypted; until then they may stay empty.
ALTER TABLE core.orders ADD COLUMN IF NOT EXISTS details text NOT NULL DEFAULT '';
DO $$ DECLARE c text; BEGIN
    FOR c IN SELECT column_name FROM information_schema.columns WHERE table_schema = 'core' AND table_name = 'orders'
             AND column_name IN ('place', 'items', 'total', 'address_id', 'payment', 'outside_id') LOOP
        IF EXISTS (SELECT 1 FROM core.orders WHERE details = '') THEN
            EXECUTE format('ALTER TABLE core.orders ALTER COLUMN %I DROP NOT NULL', c);
        ELSE
            EXECUTE format('ALTER TABLE core.orders DROP COLUMN %I', c);
        END IF;
    END LOOP;
END $$;
