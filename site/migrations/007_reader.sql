-- Only a live revision can contribute to discovery. Updating a draft does no search work.
BEGIN;
SET LOCAL lock_timeout = '5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'private destination required';
 END IF;
END $$;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE TABLE IF NOT EXISTS reader_index (
  id bigint PRIMARY KEY REFERENCES articles(id),
  live int NOT NULL,
  published_at timestamptz NOT NULL,
  section text NOT NULL,
  categories text[] NOT NULL,
  byline text NOT NULL,
  tags text[] NOT NULL,
  searchable text NOT NULL,
  FOREIGN KEY (id,live) REFERENCES versions(article_id,rev)
);
CREATE TABLE IF NOT EXISTS reader_authors (
  path text PRIMARY KEY CHECK (path ~ '^/author/[a-zA-Z0-9_-]+/$'),
  byline text UNIQUE NOT NULL CHECK(char_length(byline) BETWEEN 1 AND 80),
  summary text NOT NULL DEFAULT '' CHECK(char_length(summary)<=2000),
  desk text NOT NULL DEFAULT '' CHECK(char_length(desk)<=120)
);
CREATE TABLE IF NOT EXISTS reader_tags (
  slug text PRIMARY KEY CHECK(slug ~ '^([a-zA-Z0-9._-]|%[0-9a-f]{2})+$' AND slug NOT IN ('.','..')),
  name text UNIQUE NOT NULL CHECK(char_length(name) BETWEEN 1 AND 150)
);
-- A migrated row can have a live pointer before its original publication time.
-- Keep the future row out of LIMIT, pagination and recommendations as well.
CREATE OR REPLACE VIEW public_index WITH (security_invoker=true) AS
 SELECT * FROM reader_index WHERE published_at<=statement_timestamp();
GRANT SELECT ON reader_index,reader_authors,reader_tags,public_index TO newsroom;

CREATE OR REPLACE FUNCTION reader_entry(
  key bigint, revision int, publish_time timestamptz, content jsonb
) RETURNS reader_index LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
 SELECT key,revision,publish_time,coalesce(nullif(content->>'category',''),'economy'),
   ARRAY(SELECT coalesce(nullif(content->>'category',''),'economy')
         UNION SELECT jsonb_array_elements_text(content->'categories')),
   coalesce(content->>'author',''),
   ARRAY(SELECT lower(t) FROM jsonb_array_elements_text(content->'tags') t),
   lower(normalize(concat_ws(' ',content->>'title',content->>'author',content->>'excerpt',
     (SELECT string_agg(t,' ') FROM jsonb_array_elements_text(content->'tags') t),
     (SELECT string_agg(concat_ws(' ',regexp_replace(b->>'html','<[^>]*>','','g'),
                      b->>'alt',b->>'caption'),' ')
        FROM jsonb_array_elements(content->'blocks') b
        WHERE (b->>'kind'='paragraph' AND b->>'sourceKey' IS NOT NULL
          AND btrim(b->>'html',E' \t\n\r') IN ('[with_ad type="1"]','[with_ad type="2"]')) IS NOT TRUE)),NFC))
$$;

CREATE OR REPLACE FUNCTION update_reader_index() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='UPDATE' AND (NEW.live,NEW.published_at,NEW.in_trash) IS NOT DISTINCT FROM
                         (OLD.live,OLD.published_at,OLD.in_trash) THEN RETURN NEW; END IF;
 DELETE FROM public.reader_index WHERE id=NEW.id;
 IF NEW.live IS NOT NULL AND NOT NEW.in_trash THEN
   INSERT INTO public.reader_index
     SELECT r.* FROM public.versions v CROSS JOIN LATERAL
       public.reader_entry(NEW.id,NEW.live,NEW.published_at,v.doc) r
     WHERE (v.article_id,v.rev)=(NEW.id,NEW.live);
 END IF;
 RETURN NEW;
END$$;
REVOKE ALL ON FUNCTION update_reader_index() FROM PUBLIC;
CREATE OR REPLACE TRIGGER index_live
 AFTER INSERT OR UPDATE OF live,published_at,in_trash ON articles
 FOR EACH ROW EXECUTE FUNCTION update_reader_index();

INSERT INTO reader_index
 SELECT r.* FROM published p
 CROSS JOIN LATERAL reader_entry(p.id,p.live,p.published_at,p.doc) r
 WHERE NOT EXISTS(SELECT FROM reader_index i WHERE i.id=p.id AND i.live=p.live)
 ON CONFLICT(id) DO UPDATE SET live=EXCLUDED.live,published_at=EXCLUDED.published_at,
 section=EXCLUDED.section,categories=EXCLUDED.categories,byline=EXCLUDED.byline,
 tags=EXCLUDED.tags,searchable=EXCLUDED.searchable;
CREATE INDEX IF NOT EXISTS reader_categories ON reader_index USING gin(categories);
CREATE INDEX IF NOT EXISTS reader_tag_words ON reader_index USING gin(tags);
CREATE INDEX IF NOT EXISTS reader_match ON reader_index USING gin(searchable gin_trgm_ops);
-- Older imports have the unexpanded marker in their derived search text.
-- Recompute only matching live rows, leaving the article and its revisions intact.
DO $$
DECLARE candidate record;
BEGIN
 FOR candidate IN
   SELECT i.id,i.live,r.searchable
   FROM reader_index i
   JOIN versions v ON (v.article_id,v.rev)=(i.id,i.live)
   CROSS JOIN LATERAL reader_entry(i.id,i.live,i.published_at,v.doc) r
   WHERE i.searchable LIKE '%[with\_ad type="%' AND i.searchable IS DISTINCT FROM r.searchable
 LOOP
   UPDATE reader_index SET searchable=candidate.searchable
    WHERE (id,live)=(candidate.id,candidate.live);
 END LOOP;
END $$;
CREATE INDEX IF NOT EXISTS reader_byline ON reader_index(byline,published_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS reader_sections ON reader_index(section,published_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS reader_recent ON reader_index(published_at DESC,id DESC);
COMMIT;
