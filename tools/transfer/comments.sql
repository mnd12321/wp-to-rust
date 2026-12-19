-- Whole article threads commit together. A reimport never changes moderation.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='90s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required'; END IF;
END$$;
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE batch ON COMMIT DROP AS
 WITH decoded AS MATERIALIZED (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb j FROM raw)
 SELECT (j->>'article')::bigint article_id,(j->>'total')::int original_count,
        (j->>'open')::boolean accepting,j->'items' items FROM decoded;
ALTER TABLE batch ADD PRIMARY KEY(article_id);
CREATE TEMP TABLE incoming ON COMMIT DROP AS
 SELECT (r->>'id')::bigint id,b.article_id,(r->>'article')::bigint original_article,
        nullif((r->>'parent')::bigint,0) parent,(r->>'sourceParent')::bigint source_parent,
        r->>'author' author,r->>'content' content,(r->>'published')::timestamptz posted
 FROM batch b,LATERAL jsonb_array_elements(b.items) r;
ALTER TABLE incoming ADD PRIMARY KEY(id);
ANALYZE incoming (id,article_id,parent);
DO $$BEGIN
 IF EXISTS(SELECT FROM batch b LEFT JOIN wp_imports i USING(article_id)
      WHERE i.article_id IS NULL OR b.original_count IS DISTINCT FROM jsonb_array_length(b.items))
    OR EXISTS(SELECT FROM incoming c LEFT JOIN incoming p ON c.parent=p.id
       LEFT JOIN incoming g ON p.parent=g.id
       WHERE c.article_id IS DISTINCT FROM c.original_article OR c.id NOT BETWEEN 1 AND 199999999
       OR c.source_parent NOT BETWEEN 0 AND 199999999
       OR (c.parent IS NOT NULL AND (p.article_id IS DISTINCT FROM c.article_id OR c.source_parent<>c.parent))
       OR (c.parent IS NULL AND EXISTS(SELECT FROM incoming d WHERE d.id=c.source_parent AND d.article_id=c.article_id))
       OR g.parent IS NOT NULL)
 THEN RAISE EXCEPTION 'Missing imported article or invalid thread'; END IF;
END$$;
-- Avoid statement-trigger cache flushes on a zero-row replay. The independent
-- checks below still have to validate every existing thread and decision.
SELECT EXISTS(SELECT FROM batch b LEFT JOIN discussion_settings d USING(article_id)
 WHERE d.article_id IS NULL) AS needs_settings,
 EXISTS(SELECT FROM incoming i LEFT JOIN reader_comments c USING(id)
 WHERE c.id IS NULL) AS needs_comments \gset
\if :needs_settings
INSERT INTO discussion_settings(article_id,accepting,original_count)
 SELECT article_id,accepting,original_count FROM batch ON CONFLICT DO NOTHING;
\endif
\if :needs_comments
WITH added AS (
 INSERT INTO reader_comments(id,article_id,parent,source_parent,author,content,posted,status)
 SELECT id,article_id,parent,source_parent,author,content,posted,'approved' FROM incoming
 ORDER BY id ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM added;
\else
SELECT 0;
\endif
DO $$BEGIN
 IF EXISTS(SELECT FROM batch b LEFT JOIN discussion_settings s USING(article_id)
    WHERE (s.original_count,s.accepting) IS DISTINCT FROM (b.original_count,b.accepting))
 OR EXISTS(SELECT FROM incoming i LEFT JOIN reader_comments c USING(id)
    WHERE (i.article_id,i.parent,i.source_parent,i.author,i.content,i.posted)
        IS DISTINCT FROM (c.article_id,c.parent,c.source_parent,c.author,c.content,c.posted))
 OR EXISTS(SELECT FROM batch b JOIN reader_comments c USING(article_id)
    WHERE c.attachment IS NULL AND c.id<200000000 AND NOT EXISTS (SELECT FROM incoming i WHERE i.id=c.id))
 THEN RAISE EXCEPTION 'Comment snapshot differs from previously imported data'; END IF;
END$$;
COMMIT;
