BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required'; END IF;
END$$;

CREATE TABLE IF NOT EXISTS discussion_settings(
 article_id bigint PRIMARY KEY REFERENCES articles,
 accepting boolean NOT NULL,
 original_count integer NOT NULL CHECK(original_count>=0)
);
CREATE SEQUENCE IF NOT EXISTS comment_id START WITH 200000000;
CREATE TABLE IF NOT EXISTS reader_comments(
 id bigint PRIMARY KEY DEFAULT nextval('comment_id'),
 article_id bigint NOT NULL REFERENCES articles,
 parent bigint,
 source_parent bigint NOT NULL DEFAULT 0,
 attachment bigint CHECK(attachment IS NULL OR (attachment BETWEEN 1 AND 199999999 AND parent IS NULL)),
 author text NOT NULL DEFAULT '' CHECK(octet_length(author)<=1024),
 content text NOT NULL CHECK(octet_length(content)>0 AND octet_length(content)<=4096),
 posted timestamptz NOT NULL DEFAULT clock_timestamp(),
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','spam','trash')),
 previous text CHECK(previous IN ('pending','approved')),
 suspect boolean NOT NULL DEFAULT false,
 version integer NOT NULL DEFAULT 1 CHECK(version>0),
 receipt uuid UNIQUE,
 UNIQUE(article_id,id),
 FOREIGN KEY (article_id,parent) REFERENCES reader_comments(article_id,id),
 CHECK(parent IS NULL OR parent<id),
 CHECK((id BETWEEN 1 AND 199999999 AND receipt IS NULL)
       OR (id>=200000000 AND receipt IS NOT NULL AND octet_length(content)<=300)),
 CHECK((status IN ('trash','spam'))=(previous IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS attachment_discussions(
 comment_id bigint PRIMARY KEY REFERENCES reader_comments,
 path text NOT NULL CHECK(path ~ '^/[a-z]+/[a-zA-Z0-9_.%-]+/attachment/[a-zA-Z0-9_.%-]+/$'),
 guid text NOT NULL CHECK(guid LIKE 'https://econmingle.com/wp-content/uploads/%'),
 feed_url text NOT NULL CHECK(feed_url LIKE 'https://econmingle.com'||path||'#%'),
 headline text NOT NULL CHECK(length(headline)<=512)
);
CREATE INDEX IF NOT EXISTS responses_by_post ON reader_comments(article_id,posted,id) WHERE status='approved';
CREATE INDEX IF NOT EXISTS responses_by_parent ON reader_comments(article_id,parent);
CREATE INDEX IF NOT EXISTS responses_by_state ON reader_comments(status,posted DESC,id DESC);
CREATE TABLE IF NOT EXISTS comment_actions(
 comment_id bigint NOT NULL REFERENCES reader_comments,
 version integer NOT NULL,
 old_status text NOT NULL,
 new_status text NOT NULL,
 changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(comment_id,version)
);
CREATE OR REPLACE VIEW visible_comments WITH (security_invoker=true) AS
 SELECT c.id,c.article_id,c.parent,c.author,c.content,c.posted,
        coalesce(p.parent,c.parent,c.id) AS root_id,
        CASE WHEN p.parent IS NOT NULL THEN 3 WHEN c.parent IS NOT NULL THEN 2 ELSE 1 END AS depth
 FROM reader_comments c
 JOIN articles a ON a.id=c.article_id AND a.live IS NOT NULL AND NOT a.in_trash AND a.published_at<=statement_timestamp()
 LEFT JOIN reader_comments p ON p.id=c.parent
 LEFT JOIN reader_comments g ON g.id=p.parent
 WHERE c.attachment IS NULL AND c.status='approved' AND (c.parent IS NULL OR p.status='approved')
 AND (p.parent IS NULL OR (g.status='approved' AND g.parent IS NULL));
GRANT SELECT ON discussion_settings,reader_comments,visible_comments,attachment_discussions TO newsroom;
GRANT USAGE ON SEQUENCE comment_id TO newsroom;
GRANT INSERT(article_id,parent,author,content,receipt,suspect), UPDATE(status,previous,version)
 ON reader_comments TO newsroom;
GRANT INSERT ON comment_actions TO newsroom;
COMMIT;
