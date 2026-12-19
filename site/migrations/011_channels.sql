BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;

-- Only public identifiers and seller declarations, never executable markup or credentials.
CREATE TABLE IF NOT EXISTS channel_config(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 profile jsonb NOT NULL CHECK(jsonb_typeof(profile)='object' AND
   profile ?& ARRAY['analytics','container','client','slot','publisher','push','google','naver','ads'] AND
   profile - ARRAY['analytics','container','client','slot','publisher','push','google','naver','ads'] = '{}'::jsonb AND
   profile=jsonb_strip_nulls(profile) AND
   profile->>'analytics' ~ '^G-[A-Z0-9]{8,16}$' AND profile->>'container' ~ '^GTM-[A-Z0-9]{6,16}$' AND
   profile->>'client' ~ '^ca-pub-[0-9]{16}$' AND profile->>'slot' ~ '^[0-9]{6,14}$' AND
   profile->>'publisher' ~ '^[A-Za-z0-9_-]{1,64}$' AND profile->>'push' ~ '^[0-9]{1,16}$' AND
   profile->>'naver' ~ '^[A-Fa-f0-9]{40}$' AND jsonb_array_length(profile->'google')=3 AND
   profile->'google'->>0 ~ '^[A-Za-z0-9_-]{43}$' AND profile->'google'->>1 ~ '^[A-Za-z0-9_-]{43}$' AND
   profile->'google'->>2 ~ '^[A-Za-z0-9_-]{43}$' AND
   octet_length(profile->>'ads') BETWEEN 1 AND 65535 AND
   profile->>'ads' ~ E'^[ a-zA-Z0-9._,\\r\\n-]+$')
);
GRANT SELECT ON channel_config TO newsroom;
COMMIT;
