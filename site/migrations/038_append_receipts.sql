-- Administrative import evidence only. No client grants, sequence or public content.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
    RAISE EXCEPTION 'Private destination required';
 END IF;
END$$;
CREATE TABLE IF NOT EXISTS wp_append_receipts(
  capture text PRIMARY KEY CHECK (capture ~ '^20[0-9]{6}T[0-9]{6}Z$'),
  fingerprint text UNIQUE NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
  completed timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON wp_append_receipts FROM public,newsroom;
COMMIT;
