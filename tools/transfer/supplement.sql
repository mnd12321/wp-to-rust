-- Insert only previously unregistered tags and verified new approvals. No dispatch.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Private destination required'; END IF;
END$$;
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE raw(line text) ON COMMIT DROP;
COPY raw FROM STDIN;
__ROWS__
\.
CREATE TEMP TABLE labels ON COMMIT DROP AS
 SELECT (t->>'id')::bigint id,t->>'kind' kind,t->>'name' AS name,t->>'slug' slug
 FROM raw,LATERAL jsonb_array_elements(convert_from(decode(line,'hex'),'UTF8')::jsonb->'tags') t;
ALTER TABLE labels ADD PRIMARY KEY(id);
CREATE TEMP TABLE approved ON COMMIT DROP AS
 SELECT (c->>'id')::bigint id,(c->>'article')::bigint article_id,(c->>'parent')::bigint parent,
        c->>'author' author, c->>'content' content,(c->>'published')::timestamptz posted,
        (c->>'expected')::integer expected,(c->>'accepting')::boolean accepting
 FROM raw,LATERAL jsonb_array_elements(convert_from(decode(line,'hex'),'UTF8')::jsonb->'approved') c;
ALTER TABLE approved ADD PRIMARY KEY(id);
DO $$BEGIN
 IF EXISTS(SELECT FROM labels WHERE kind IS DISTINCT FROM 'post_tag' OR id NOT BETWEEN 1 AND 199999999)
 OR EXISTS(SELECT FROM approved a LEFT JOIN published p ON p.id=a.article_id
     LEFT JOIN wp_imports w ON w.article_id=a.article_id
     LEFT JOIN discussion_settings d ON d.article_id=a.article_id
     WHERE a.id NOT BETWEEN 1 AND 199999999 OR a.parent IS NULL OR a.parent<0 OR a.parent>=a.id
        OR a.posted>statement_timestamp()
        OR p.id IS NULL OR w.article_id IS NULL OR p.published_at>a.posted
        OR (a.expected,a.accepting) IS DISTINCT FROM (d.original_count,d.accepting)
        OR a.expected IS DISTINCT FROM
          (SELECT count(*) FROM reader_comments c WHERE c.article_id=a.article_id
           AND c.attachment IS NULL AND c.id<200000000 AND c.status='approved'))
 THEN RAISE EXCEPTION 'Unconfirmed label or public discussion evidence'; END IF;
END$$;
-- No ON CONFLICT. A pre-existing ID, slug, name or comment invalidates this checkpoint.
INSERT INTO reader_tags(slug,name) SELECT slug,name FROM labels;
INSERT INTO automation_terms(id,kind,name,slug) SELECT id,kind,name,slug FROM labels;
INSERT INTO reader_comments(id,article_id,parent,source_parent,author,content,posted,status)
 SELECT id,article_id,NULLIF(parent,0),parent,author,content,posted,'approved' FROM approved;
UPDATE discussion_settings d SET original_count=d.original_count+changes.n
 FROM (SELECT article_id,count(*) n FROM approved GROUP BY article_id) changes
 WHERE d.article_id=changes.article_id;
DO $$BEGIN
 -- Verify after inserting the entire batch so children may precede their parent in the input.
 IF EXISTS(SELECT FROM approved a LEFT JOIN visible_comments v USING(id)
           LEFT JOIN visible_comments p ON p.id=a.parent AND p.article_id=a.article_id
           WHERE v.id IS NULL OR (a.parent<>0 AND (p.id IS NULL OR p.posted>a.posted)))
 OR EXISTS(SELECT FROM approved a JOIN reader_comments old ON old.source_parent=a.id
           WHERE old.parent IS NULL AND old.article_id=a.article_id)
 OR EXISTS(SELECT FROM approved a LEFT JOIN reader_comments c USING(id)
           WHERE (c.article_id,c.author,c.content,c.posted,c.status,c.parent,c.source_parent)
            IS DISTINCT FROM (a.article_id,a.author,a.content,a.posted,'approved'::text,NULLIF(a.parent,0),a.parent))
 OR EXISTS(SELECT FROM discussion_settings d INNER JOIN approved a USING(article_id)
    WHERE d.original_count<>(SELECT count(*) FROM reader_comments c WHERE c.article_id=d.article_id
                             AND c.attachment IS NULL AND c.id<200000000 AND c.status='approved'))
 THEN RAISE EXCEPTION 'Inserted discussion differs from evidence'; END IF;
END$$;
COMMIT;
