-- Optional: keep updated_at current automatically (idempotent). Needs PL/pgSQL.
-- Without this file, the application sets updated_at itself.
CREATE OR REPLACE FUNCTION core.touch_updated_at() RETURNS trigger AS $$
BEGIN NEW.updated_at := now(); RETURN NEW; END; $$ LANGUAGE plpgsql;

CREATE OR REPLACE TRIGGER trg_touch BEFORE UPDATE ON core.users      FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
CREATE OR REPLACE TRIGGER trg_touch BEFORE UPDATE ON brief.companies FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
CREATE OR REPLACE TRIGGER trg_touch BEFORE UPDATE ON people.contacts FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
CREATE OR REPLACE TRIGGER trg_touch BEFORE UPDATE ON book.chapters   FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
CREATE OR REPLACE TRIGGER trg_touch BEFORE UPDATE ON book.outline    FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
