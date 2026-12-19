BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;

-- No historic form submissions, live recipients or outbound relay credentials.
CREATE TABLE IF NOT EXISTS inquiries(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 receipt uuid UNIQUE NOT NULL,
 received timestamptz NOT NULL DEFAULT clock_timestamp(),
 form smallint NOT NULL CHECK(form=3),
 rehearsal boolean NOT NULL DEFAULT true CHECK(rehearsal),
 policy text NOT NULL CHECK(policy ~ '^[0-9a-f]{64}$'),
 consent boolean NOT NULL CHECK(consent),
 name text NOT NULL CHECK(length(name) BETWEEN 1 AND 100),
 email text NOT NULL CHECK(length(email)<=254 AND lower(split_part(email,'@',2))='example.test'),
 message text NOT NULL CHECK(length(message) BETWEEN 1 AND 5000),
 risk text NOT NULL CHECK(risk IN ('clear','trap','links')),
 state text NOT NULL CHECK(state IN ('pending','resolved','spam')),
 previous text CHECK(previous IN ('pending','resolved')),
 version int NOT NULL DEFAULT 1 CHECK(version>0),
 delivery text NOT NULL CHECK(delivery IN ('queued','retry','failed','held','captured')),
 attempts int NOT NULL DEFAULT 0 CHECK(attempts>=0),
 due timestamptz,
 CHECK((state='spam')=(previous IS NOT NULL)),
 CHECK((delivery IN ('queued','retry'))=(due IS NOT NULL)),
 CHECK(state<>'spam' OR delivery IN ('held','captured')),
 CHECK(delivery<>'held' OR state='spam')
);
CREATE INDEX IF NOT EXISTS inquiry_status ON inquiries(state,id DESC);
CREATE INDEX IF NOT EXISTS inquiry_limit ON inquiries(lower(email),received DESC);
CREATE INDEX IF NOT EXISTS inquiry_received ON inquiries(received DESC);
CREATE INDEX IF NOT EXISTS inquiry_due ON inquiries(due,id) WHERE due IS NOT NULL;
CREATE TABLE IF NOT EXISTS inquiry_events(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 inquiry_id bigint NOT NULL REFERENCES inquiries,
 time_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 actor uuid REFERENCES staff_accounts,
 action text NOT NULL CHECK(action IN ('receive','spam','resolve','reopen','restore','retry','captured','delayed','failed'))
);
CREATE INDEX IF NOT EXISTS inquiry_history ON inquiry_events(inquiry_id,id DESC);
CREATE TABLE IF NOT EXISTS inquiry_mailbox(
 inquiry_id bigint PRIMARY KEY REFERENCES inquiries,
 received timestamptz NOT NULL DEFAULT clock_timestamp(),
 template text NOT NULL CHECK(template='contact-received-v1'),
 subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 180),
 body text NOT NULL CHECK(length(body) BETWEEN 1 AND 1024)
);
GRANT SELECT,INSERT ON inquiries,inquiry_events,inquiry_mailbox TO newsroom;
GRANT UPDATE(state,previous,version,delivery,attempts,due) ON inquiries TO newsroom;
GRANT USAGE ON SEQUENCE inquiries_id_seq,inquiry_events_id_seq TO newsroom;
COMMIT;
