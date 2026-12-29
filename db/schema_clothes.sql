-- What each person's assistant wears (web/clothes.py): an everyday outfit, and the festivals it dresses up for.
-- Nothing is guessed: only New Year is on until the person chooses. Idempotent. Applied after schema_helper.sql.
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS outfit text NOT NULL DEFAULT '' CHECK (length(outfit) <= 40);
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS festivals text[] NOT NULL DEFAULT '{new-year}';
