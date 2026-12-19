BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE old_addresses ON COMMIT DROP AS
 SELECT (j->>'id')::bigint AS id,j->>'path' AS path,j->>'canonical' AS canonical
 FROM (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb j FROM raw) q;
ALTER TABLE old_addresses ADD PRIMARY KEY(path);
DO $$BEGIN
 IF EXISTS (SELECT FROM old_addresses a LEFT JOIN wp_imports i ON i.article_id=a.id
   LEFT JOIN paths p ON a.id=p.article_id AND p.active AND p.path=a.canonical
   WHERE p.path IS NULL OR i.article_id IS NULL OR a.path=a.canonical
      OR (split_part(a.path,'/',2)<>split_part(a.canonical,'/',2)
        AND encode(sha256(convert_to(a.path||chr(10)||a.canonical,'UTF8')),'hex')
               <>'bf894e5e8f29c2ff977ffe27929f029beee45a59949f5c751ed6d1f6a88e5e1e')
      OR a.path !~ '^/[a-z]+/([A-Za-z0-9._-]|%[89a-f][0-9a-f])+/$'
      OR split_part(a.path,'/',3) IN ('.','..') OR length(a.path)>900)
 THEN RAISE EXCEPTION 'Not a verified historical path'; END IF;
END$$;
WITH rows AS (
 INSERT INTO paths(path,article_id,active) SELECT path,id,true FROM old_addresses
 ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM rows;
DO $$BEGIN
 IF EXISTS (SELECT FROM old_addresses a LEFT JOIN paths p ON p.path=a.path
  WHERE p.article_id IS DISTINCT FROM a.id OR NOT p.active)
 THEN RAISE EXCEPTION 'Existing alias or reservation conflicts with imported link'; END IF;
END$$;
COMMIT;
