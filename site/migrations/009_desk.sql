-- Latest revision metadata for the private editor only. Never feed this data to public queries.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'private destination required';
 END IF;
END $$;

CREATE TABLE IF NOT EXISTS desk_heads (
 id bigint PRIMARY KEY REFERENCES articles(id), version int NOT NULL,
 title text NOT NULL, category text NOT NULL, author text NOT NULL, featured bigint,
 searchable text NOT NULL,
 FOREIGN KEY(id,version) REFERENCES versions(article_id,rev)
);

CREATE OR REPLACE FUNCTION desk_head(key bigint,revision int,content jsonb)
 RETURNS desk_heads LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
 SELECT key,revision,coalesce(content->>'title',''),coalesce(content->>'category','economy'),
        coalesce(content->>'author',''),(content->>'featured')::bigint,
        lower(normalize(concat_ws(' ',content->>'title',content->>'author',
            (SELECT string_agg(t,' ') FROM jsonb_array_elements_text(content->'tags') t),
            key::text),NFC))
$$;

CREATE OR REPLACE FUNCTION index_desk_head() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='UPDATE' AND NEW.head IS NOT DISTINCT FROM OLD.head THEN RETURN NEW; END IF;
 DELETE FROM public.desk_heads WHERE id=NEW.id;
 IF NEW.head IS NOT NULL THEN
   INSERT INTO public.desk_heads
     SELECT h.* FROM public.versions v CROSS JOIN LATERAL
       public.desk_head(NEW.id,NEW.head,v.doc) h
     WHERE (v.article_id,v.rev)=(NEW.id,NEW.head);
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION index_desk_head() FROM PUBLIC;
CREATE OR REPLACE TRIGGER index_latest_edit AFTER INSERT OR UPDATE OF head ON articles
 FOR EACH ROW EXECUTE FUNCTION index_desk_head();

INSERT INTO desk_heads SELECT h.*
 FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.head)
 CROSS JOIN LATERAL desk_head(a.id,a.head,v.doc) h
 WHERE NOT EXISTS (SELECT FROM desk_heads d WHERE d.id=a.id AND d.version=a.head)
 ON CONFLICT(id) DO UPDATE SET version=EXCLUDED.version,title=EXCLUDED.title,
   author=EXCLUDED.author,category=EXCLUDED.category,featured=EXCLUDED.featured,
   searchable=EXCLUDED.searchable;

CREATE INDEX IF NOT EXISTS desk_match ON desk_heads USING gin(searchable gin_trgm_ops);
CREATE INDEX IF NOT EXISTS desk_author ON desk_heads(author);
CREATE INDEX IF NOT EXISTS desk_category ON desk_heads(category);
CREATE INDEX IF NOT EXISTS desk_recent ON articles(changed_at DESC,id DESC);

-- The scheduling worker can change a post's status without creating another revision.
CREATE OR REPLACE VIEW desk_items WITH (security_invoker=true) AS
 SELECT h.*,a.changed_at, a.live, a.due,a.retry_at IS NOT NULL AS media_hold,
    CASE WHEN a.live IS NOT NULL THEN a.live_path END AS live_path,
    CASE WHEN a.in_trash THEN 'trash' WHEN a.planned IS NOT NULL THEN 'scheduled'
         WHEN a.live IS NOT NULL THEN 'published' ELSE 'draft' END AS status
 FROM desk_heads h JOIN articles a ON (a.id,a.head)=(h.id,h.version);
GRANT SELECT ON desk_heads,desk_items TO newsroom;
COMMIT;
