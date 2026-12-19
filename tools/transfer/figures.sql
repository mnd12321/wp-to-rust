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
 SELECT (j->>'article')::bigint AS article_id,(j->>'number')::int AS ordinal,j->>'token' AS token,j->'parts' AS parts
 FROM (SELECT convert_from(decode(line,'hex'),'UTF8')::jsonb j FROM raw) d;
ALTER TABLE incoming ADD PRIMARY KEY(article_id,ordinal);
CREATE TEMP TABLE images ON COMMIT DROP AS
 SELECT b.article_id,b.ordinal,b.token,i.reason,i.stated,p->>'original' AS original,
  p->>'src' AS src,p->>'key' AS path_hash,p->>'target' AS target_hash,p->>'digest' AS digest,
  (p->>'width')::int AS w,(p->>'height')::int AS h
 FROM incoming b JOIN wp_review_issues i USING(article_id,ordinal,token)
 CROSS JOIN LATERAL jsonb_array_elements(b.parts) p WHERE p->>'type'='photo';
DO $$BEGIN
 IF EXISTS(SELECT FROM incoming b LEFT JOIN wp_review_issues i USING(article_id,ordinal,token)
   LEFT JOIN wp_blocks w USING(article_id,token)
   WHERE i.reason IS NULL OR i.reason IN ('id-conflict','embed','video') OR w.projection->>'kind'<>'legacy')
 OR EXISTS(SELECT FROM wp_review_issues i WHERE i.reason IN ('known-404','unmapped','external')
          AND (SELECT count(*) FROM images f WHERE (f.article_id,f.ordinal,f.original)=(i.article_id,i.ordinal,i.url))<>1)
 OR EXISTS(SELECT article_id,ordinal FROM wp_review_issues WHERE reason NOT IN ('id-conflict','embed','video')
           EXCEPT SELECT article_id,ordinal FROM incoming)
 OR EXISTS(SELECT FROM incoming b CROSS JOIN LATERAL jsonb_array_elements(b.parts) p
   WHERE NOT coalesce(p->>'type' IN ('photo','text'),false)
      OR (p->>'type'='text' AND coalesce(p->>'body','')='')
      OR (p->>'type'='photo' AND NOT coalesce(jsonb_typeof(p->'alt')='string' AND jsonb_typeof(p->'caption')='string'
           AND ((p->>'observed' IS NOT NULL)=(p->>'src' LIKE 'https://car.withnews.kr/%')),false)))
 OR EXISTS(SELECT FROM images f JOIN wp_blocks w USING(article_id,token)
   WHERE NOT coalesce(position(f.original in w.source)>0 AND f.w BETWEEN 1 AND 16384 AND f.h BETWEEN 1 AND 16384
     AND CASE WHEN f.reason='external' THEN f.src=f.original AND f.src LIKE 'https://car.withnews.kr/wp-content/uploads/%'
       AND f.path_hash IS NULL AND f.target_hash IS NULL AND f.digest IS NULL
     ELSE f.original LIKE 'https://econmingle.com/wp-content/uploads/%' AND f.src LIKE '/wp-content/uploads/%'
          AND f.path_hash ~ '^[a-f0-9]{64}$' AND f.target_hash ~ '^[a-f0-9]{64}$'
          AND (f.path_hash=f.target_hash)=(f.reason<>'known-404') END,false))
 OR EXISTS(SELECT FROM images f LEFT JOIN wp_image_routes r ON r.path_hash=f.target_hash
   LEFT JOIN media_objects m ON m.object_key=r.object_key LEFT JOIN wp_offloaded offsite ON offsite.object_key=m.object_key
   WHERE f.reason<>'external' AND (r.path_hash IS NULL OR m.sha256 IS DISTINCT FROM f.digest
     OR offsite.object_key IS NOT NULL OR (f.reason<>'known-404' AND f.src<>r.path)))
 OR EXISTS(SELECT FROM images f LEFT JOIN wp_image_routes r ON r.path_hash=f.target_hash
   WHERE f.reason='known-404' AND (r.mime<>'image/png'
    OR f.original<>'https://econmingle.com'||f.src OR r.path<>left(f.src,-4)||'-scaled.png'
    OR f.path_hash<>encode(sha256(convert_to(substr(f.src,length('/wp-content/uploads/')+1),'UTF8')),'hex')
    OR NOT EXISTS(SELECT FROM wp_image_owners o WHERE o.path_hash=f.target_hash AND o.kind='full'
                                AND (o.media_id,o.width,o.height)=(f.stated,f.w,f.h))
    OR EXISTS(SELECT FROM wp_image_routes m WHERE m.path_hash=f.path_hash)
    OR EXISTS(SELECT FROM wp_static_responses s WHERE s.path_hash=f.path_hash)
    OR EXISTS(SELECT FROM media_files m WHERE m.path=f.src)))
 THEN RAISE EXCEPTION 'Unverified layout or recovery image'; END IF;
END$$;
WITH added AS (
 INSERT INTO wp_figure_blocks SELECT * FROM incoming ON CONFLICT DO NOTHING RETURNING 1
) SELECT count(*) FROM added;
INSERT INTO wp_recovered(path_hash,path,target_hash,article_id,ordinal)
 SELECT path_hash,src,target_hash,article_id,ordinal FROM images WHERE reason='known-404' ON CONFLICT DO NOTHING;
DO $$BEGIN
 IF EXISTS(SELECT * FROM incoming EXCEPT SELECT * FROM wp_figure_blocks)
 OR EXISTS(SELECT * FROM wp_figure_blocks EXCEPT SELECT * FROM incoming)
 OR EXISTS(SELECT path_hash,src,target_hash,article_id,ordinal FROM images WHERE reason='known-404'
           EXCEPT SELECT * FROM wp_recovered)
 OR EXISTS (SELECT article_id,ordinal FROM wp_review_issues WHERE reason='known-404'
           EXCEPT SELECT article_id,ordinal FROM wp_recovered)
 THEN RAISE EXCEPTION 'Existing figures or historical addresses differ'; END IF;
END$$;
COMMIT;
