-- Reserve the current draft and any still-public or scheduled identity.
-- An edit without a metadata patch inherits the latest earlier snapshot.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'private destination required';
 END IF;
END $$;

CREATE TABLE IF NOT EXISTS stock_versions(
 article_id bigint NOT NULL,rev int NOT NULL,
 content_type text NOT NULL,theme_key text NOT NULL,aliases text[] NOT NULL,
 stock_code text NOT NULL,run_id text NOT NULL,version text NOT NULL,
 PRIMARY KEY(article_id,rev),FOREIGN KEY (article_id,rev) REFERENCES versions,
 CHECK(theme_key<>'' OR cardinality(aliases)=0),
 CHECK(stock_code='' OR stock_code ~ '^[0-9]+$'),
 CHECK(length(theme_key)<=200 AND cardinality(aliases)<=100)
);
CREATE OR REPLACE VIEW stock_current WITH(security_invoker=true) AS
 SELECT DISTINCT ON(article_id) * FROM stock_versions ORDER BY article_id,rev DESC;
CREATE TABLE IF NOT EXISTS stock_names(
 kind text NOT NULL CHECK(kind IN ('theme','code')),
 identity text NOT NULL CHECK(length(identity) BETWEEN 1 AND 200),
 article_id bigint NOT NULL REFERENCES articles, is_primary boolean NOT NULL,
 PRIMARY KEY (kind,identity)
);
CREATE INDEX IF NOT EXISTS stock_holder ON stock_names(article_id);
GRANT SELECT,INSERT ON stock_versions TO newsroom;
GRANT SELECT ON stock_current TO newsroom;
REVOKE ALL ON stock_names FROM public,newsroom;

CREATE OR REPLACE FUNCTION refresh_stock_names() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
 id_to_refresh bigint;
 x record;
BEGIN
 IF TG_TABLE_NAME='articles' THEN
   id_to_refresh:=NEW.id;
   IF NOT EXISTS (SELECT FROM public.stock_versions WHERE article_id=id_to_refresh) THEN RETURN NULL; END IF;
 ELSE
   id_to_refresh:=NEW.article_id;
 END IF;
 DELETE FROM public.stock_names WHERE article_id=id_to_refresh;
 -- Consistent order for concurrent changes. Uniqueness across theme names
 -- and their aliases is enforced by the database, even for trashed articles.
 FOR x IN
  WITH active AS MATERIALIZED (
    SELECT DISTINCT s.* FROM public.articles a CROSS JOIN LATERAL unnest(ARRAY[a.head,a.live,a.planned]) point(rev)
    CROSS JOIN LATERAL (SELECT * FROM public.stock_versions m
      WHERE m.article_id=a.id AND m.rev<=point.rev ORDER BY m.rev DESC LIMIT 1) s
    WHERE a.id=id_to_refresh
  ), ids AS (
    SELECT 'theme' AS kind,theme_key AS name,true AS key FROM active
    UNION ALL SELECT 'theme',unnest(aliases),false FROM active
    UNION ALL SELECT 'code',stock_code,true FROM active
  ) SELECT kind,name,bool_or(key) AS main FROM ids WHERE name<>'' GROUP BY kind,name ORDER BY kind,name
 LOOP
  INSERT INTO public.stock_names(kind,identity,article_id,is_primary)
    VALUES(x.kind,x.name,id_to_refresh,x.main) ON CONFLICT DO NOTHING;
  IF NOT FOUND THEN
    IF x.kind='code' THEN RAISE EXCEPTION USING ERRCODE='P2011',MESSAGE='stock_code_conflict';
    ELSIF x.main AND EXISTS(SELECT FROM public.stock_names WHERE kind=x.kind AND identity=x.name AND is_primary) THEN
      RAISE EXCEPTION USING ERRCODE='P2012',MESSAGE='theme_key_conflict';
    ELSE RAISE EXCEPTION USING ERRCODE='P2013',MESSAGE='theme_alias_collision';
    END IF;
  END IF;
 END LOOP;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION refresh_stock_names() FROM public;
CREATE OR REPLACE TRIGGER stock_edit AFTER INSERT ON stock_versions
 FOR EACH ROW EXECUTE FUNCTION refresh_stock_names();
CREATE OR REPLACE TRIGGER stock_release AFTER UPDATE OF live,planned ON articles
 FOR EACH ROW WHEN (OLD.live IS DISTINCT FROM NEW.live OR OLD.planned IS DISTINCT FROM NEW.planned)
 EXECUTE FUNCTION refresh_stock_names();
COMMIT;
