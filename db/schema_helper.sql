-- What each person calls their assistant. Empty = the name the app starts with (web/helper.py).
-- Idempotent. Applied by db/apply_schema.py after schema_skills.sql.
ALTER TABLE core.users ADD COLUMN IF NOT EXISTS helper_name text NOT NULL DEFAULT '' CHECK (length(helper_name) <= 24);
