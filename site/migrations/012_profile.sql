BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;
ALTER TABLE reader_authors ADD COLUMN IF NOT EXISTS page_title text NOT NULL DEFAULT '' CHECK(length(page_title)<=600);
ALTER TABLE reader_authors ADD COLUMN IF NOT EXISTS description text NOT NULL DEFAULT '' CHECK(length(description)<=2000);
COMMIT;
