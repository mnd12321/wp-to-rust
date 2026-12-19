BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;
-- The logo is a verified legacy path. The public identity contains no account data.
CREATE TABLE IF NOT EXISTS publisher_identity(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 logo_key text NOT NULL REFERENCES wp_image_routes(path_hash),
 profile jsonb NOT NULL CHECK(
   jsonb_typeof(profile)='object' AND octet_length(profile::text) BETWEEN 100 AND 16384
   AND profile ?& ARRAY['key','logo','links','email','phone','legal','street','city','region','postal','country','latitude','longitude']
   AND profile->>'key'=logo_key AND jsonb_typeof(profile->'links')='array'
   AND jsonb_array_length(profile->'links')=4
   AND profile->>'email' ~ '^[a-zA-Z0-9._+-]+@econmingle\.com$'
   AND profile->>'phone' ~ '^\+82[- 0-9]{8,17}$'
   AND profile->>'logo' ~ '^/wp-content/uploads/20[0-9]{2}/(0[1-9]|1[0-2])/[^/?#]+[.](jpg|png|webp)$'
   AND profile::text !~ '[<>]'
 )
);
GRANT SELECT ON publisher_identity TO newsroom;
COMMIT;
