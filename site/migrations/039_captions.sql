-- Describe a single formatting run in a preserved image caption. No HTML or
-- original block is made available to the reader. Ignore unrecognised markup.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required'; END IF;
END$$;
CREATE INDEX IF NOT EXISTS wp_caption_candidates ON wp_blocks(article_id)
 WHERE projection->>'kind'='image'
   AND (source LIKE '%<br>%' OR source LIKE '%<strong>%' OR source LIKE '%<a href="%');
CREATE OR REPLACE VIEW wp_caption_marks WITH (security_barrier=true) AS
 WITH candidates AS (
   SELECT article_id,token,projection->>'caption' AS caption,
      (projection->>'asset')::bigint AS asset,projection->>'variant' AS variant,
      m
   FROM wp_blocks
   CROSS JOIN LATERAL regexp_match(source,
       $rx$<figcaption(?: [^<>]*)?>([^<>]*)(?:<br>|<strong>([^<>]+)</strong>|<a href="(https?://(?:[a-zA-Z0-9-]+[.])+[a-zA-Z]{2,63}/[a-zA-Z0-9_./@~-]+(?:[?]idxno=[0-9]{1,16})?)">([^<>]+)</a>)([^<>]*)</figcaption>$rx$) AS parts(m)
   WHERE projection->>'kind'='image'
     AND (source LIKE '%<br>%' OR source LIKE '%<strong>%' OR source LIKE '%<a href="%')
     AND octet_length(source)<=65536 AND token=projection->>'sourceKey'
     AND token ~ '^[a-f0-9]{64}$' AND projection->>'asset' ~ '^[0-9]{1,18}$'
     AND projection->>'variant' IS NOT NULL AND coalesce(projection->>'credit','')=''
 )
 SELECT article_id,token,caption,asset,variant,
    CASE WHEN m[2] IS NOT NULL THEN 'strong' WHEN m[3] IS NOT NULL THEN 'a' ELSE 'br' END AS mark,
    least(length(caption),length(ltrim(m[1]))) AS start_at,
    length(coalesce(m[2],m[4],'')) AS span_len,m[3] AS href
 FROM candidates
 WHERE m IS NOT NULL AND caption<>'' AND length(caption)<=12000
   AND btrim(m[1]||coalesce(m[2],m[4],'')||m[5])=caption
   AND (m[3] IS NULL OR (length(m[3])<=2048 AND lower(m[3]) NOT LIKE '%/wp-admin/%'));
GRANT SELECT ON wp_caption_marks TO newsroom;
COMMIT;
