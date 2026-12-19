BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'private destination required'; END IF;
END $$;

-- Six public documents. HTML, form submissions, cookies and executable tags are not imported.
CREATE TABLE IF NOT EXISTS info_pages(
 id bigint PRIMARY KEY CHECK(id>0),
 path text UNIQUE NOT NULL CHECK(path IN
   ('/about/','/contact/','/terms/','/privacy/','/youthpolicy/','/editorial-guidelines/')),
 published timestamptz NOT NULL,
 modified timestamptz NOT NULL CHECK(modified>=published),
 image text CHECK(image ~ '^/wp-content/uploads/20[0-9]{2}/(0[1-9]|1[0-2])/[^/?#]+$'),
 contents jsonb NOT NULL CHECK (
   jsonb_typeof(contents)='object' AND octet_length(contents::text)<524288 AND
   contents ?& ARRAY['title','events','meta','consent','image'] AND
   jsonb_typeof(contents->'events')='array' AND jsonb_array_length(contents->'events') BETWEEN 1 AND 4096 AND
   jsonb_typeof(contents->'meta')='object' AND
   length(contents->>'title') BETWEEN 1 AND 128 AND
   (path='/contact/')=(length(contents->>'consent')>0)
 ),
 CHECK((path='/about/')=(image IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS info_location(
 singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
 kml text NOT NULL CHECK(octet_length(kml) BETWEEN 1 AND 16384 AND kml !~* '<!(doctype|entity)|<script'),
 modified timestamptz NOT NULL
);
GRANT SELECT ON info_pages,info_location TO newsroom;
COMMIT;
