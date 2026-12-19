-- A public attachment reply belongs in the original RSS but not the article's own thread.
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
CREATE TEMP TABLE extra ON COMMIT DROP AS
 SELECT (j->>'id')::bigint id,(j->>'article')::bigint article_id,(j->>'asset')::bigint attachment,
 (j->>'published')::timestamptz posted,j->>'author' author,j->>'content' content,
 j->>'path' path,j->>'guid' guid,j->>'link' feed_url,j->>'caption' headline
 FROM (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb j FROM raw) d;
DO $$BEGIN
 IF (SELECT count(*) FROM extra)<>1 OR NOT EXISTS (
    SELECT FROM extra e JOIN wp_imports i USING(article_id)
    JOIN paths p ON p.article_id=e.article_id AND p.active AND p.path=split_part(e.path,'/attachment/',1)||'/'
    WHERE e.id BETWEEN 1 AND 199999999 AND right(e.feed_url,length('#comment-'||e.id::text))='#comment-'||e.id::text)
 THEN RAISE EXCEPTION 'Invalid public attachment reference'; END IF;
END$$;
WITH added AS (
 INSERT INTO reader_comments(id,article_id,attachment,posted,author,content,status)
 SELECT id,article_id,attachment,posted,author,content,'approved' FROM extra
 ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM added;
INSERT INTO attachment_discussions(comment_id,path,guid,feed_url,headline)
 SELECT id,path,guid,feed_url,headline FROM extra ON CONFLICT DO NOTHING;
DO $$BEGIN
 IF EXISTS(SELECT * FROM extra EXCEPT SELECT c.id,c.article_id,c.attachment,c.posted,c.author,c.content,
   d.path,d.guid,d.feed_url,d.headline FROM reader_comments c JOIN attachment_discussions d ON d.comment_id=c.id)
 THEN RAISE EXCEPTION 'Attachment comment mismatch'; END IF;
END$$;
COMMIT;
