BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
    RAISE EXCEPTION 'Private destination required'; END IF;
END$$;
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE incoming ON COMMIT DROP AS
 SELECT (j->>'article')::bigint AS article_id,(j->>'number')::int AS ordinal,
  j->>'token' AS token,j->>'reason' AS reason,(j->>'stated')::bigint AS stated,
  (j->>'actual')::bigint AS actual,j->>'url' AS url
 FROM (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb j FROM raw) d;
ALTER TABLE incoming ADD PRIMARY KEY(article_id,ordinal);
DO $$BEGIN
 IF EXISTS(SELECT FROM incoming i
    LEFT JOIN wp_reconciliation r USING(article_id)
    LEFT JOIN versions v ON (v.article_id,v.rev)=(i.article_id,1)
    LEFT JOIN wp_blocks b ON (b.article_id,b.token)=(i.article_id,i.token)
    WHERE r.content_review IS DISTINCT FROM true
     OR v.doc->'blocks'->(i.ordinal-1)->>'sourceKey' IS DISTINCT FROM i.token
     OR (i.url IS NOT NULL AND position(i.url in b.source)=0))
 OR EXISTS(SELECT article_id FROM wp_reconciliation WHERE content_review
           EXCEPT SELECT article_id FROM incoming)
 THEN RAISE EXCEPTION 'Wrong article or incomplete review manifest'; END IF;
END$$;
WITH added AS (
 INSERT INTO wp_review_issues SELECT * FROM incoming ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM added;
DO $$BEGIN
 IF EXISTS(SELECT * FROM incoming EXCEPT SELECT * FROM wp_review_issues)
 OR EXISTS(SELECT * FROM wp_review_issues EXCEPT SELECT * FROM incoming)
 THEN RAISE EXCEPTION 'Review evidence changed'; END IF;
END$$;
COMMIT;
