BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required'; END IF;
END$$;

-- Only offline migration tools can register evidence. This table has no HTML.
CREATE TABLE IF NOT EXISTS wp_review_issues(
 article_id bigint NOT NULL REFERENCES wp_reconciliation,
 ordinal int NOT NULL CHECK(ordinal>0),
 token text NOT NULL CHECK(token ~ '^[0-9a-f]{64}$'),
 reason text NOT NULL CHECK(reason IN ('external','known-404','unmapped','id-conflict',
     'container','layout-image','gallery','video','embed')),
 stated bigint CHECK(stated>0), actual bigint CHECK(actual>0), url text,
 PRIMARY KEY(article_id,ordinal),
 FOREIGN KEY(article_id,token) REFERENCES wp_blocks(article_id,token),
 CHECK((url IS NOT NULL)=(reason IN ('external','known-404','unmapped','id-conflict'))),
 CHECK(url IS NULL OR (length(url)<=2048 AND url !~ '[[:space:][:cntrl:]<>?#]'
   AND CASE WHEN reason='external' THEN starts_with(url,'https://car.withnews.kr/')
       ELSE starts_with(url,'https://econmingle.com/wp-content/uploads/') END)),
 CHECK((actual IS NOT NULL)=(reason='id-conflict'))
);
CREATE TABLE IF NOT EXISTS review_actions(
 article_id bigint NOT NULL REFERENCES wp_reconciliation,
 live int NOT NULL, serial int NOT NULL CHECK(serial>0),
 evidence text NOT NULL CHECK(evidence ~ '^[0-9a-f]{64}$'),
 checked boolean NOT NULL, choices text[] NOT NULL,
 account uuid REFERENCES staff_accounts,
 at timestamptz NOT NULL DEFAULT clock_timestamp(),
 rehearsal boolean NOT NULL DEFAULT true CHECK(rehearsal),
 PRIMARY KEY(article_id,serial),
 FOREIGN KEY(article_id,live) REFERENCES versions(article_id,rev),
 CHECK(choices<@ARRAY['keep','replace','remove'] AND (checked OR cardinality(choices)=0))
);
GRANT SELECT ON wp_review_issues TO newsroom;
GRANT SELECT,INSERT ON review_actions TO newsroom;

-- Tie checks to the public revision, inputs to both renderers and the photo
-- metadata. Draft-only saves do not invalidate checks of the live revision.
CREATE OR REPLACE VIEW review_candidates WITH (security_invoker=true) AS
 SELECT a.id,a.head,a.live,p.path,p.published_at,p.doc,
  coalesce(p.doc->>'title',h.title) AS title,coalesce(p.doc->>'author',h.author) AS author,
  r.content_review,r.search_review,k.issues,
  a.live IS NOT NULL AND (NOT r.content_review OR jsonb_array_length(k.issues)>0) AS ready,
  encode(sha256(convert_to(jsonb_build_array(w.source_digest,r.search_review,k.issues,a.live,p.path,
   extract(epoch FROM p.published_at),extract(epoch FROM p.updated),p.doc,
   (SELECT jsonb_agg(jsonb_build_array(m.id,m.path,m.thumb,m.digest,m.version,m.width,m.height,
       m.alt,m.caption,m.credit,m.description,
       (SELECT jsonb_agg(jsonb_build_array(b.path,b.width,b.height) ORDER BY b.path,b.width,b.height)
        FROM resolved_variants b WHERE b.media_id=m.id)) ORDER BY m.id)
    FROM media m WHERE m.id=ANY(sitemap_assets(p.doc))),
   (SELECT jsonb_agg(to_jsonb(v) ORDER BY v.token) FROM wp_videos v WHERE v.article_id=a.id)
  )::text,'UTF8')),'hex') AS inputs
 FROM wp_reconciliation r JOIN wp_imports w USING(article_id)
 JOIN articles a ON a.id=r.article_id JOIN desk_heads h ON h.id=a.id
 LEFT JOIN published p ON a.id=p.id
 CROSS JOIN LATERAL (
   SELECT coalesce(jsonb_agg(jsonb_build_object('number',i.ordinal,'reason',i.reason,
      'stated',i.stated,'actual',i.actual,'url',i.url,
      'retained',coalesce((p.doc->'blocks') @> jsonb_build_array(jsonb_build_object('sourceKey',i.token)),false))
      ORDER BY i.ordinal),'[]'::jsonb) AS issues
   FROM wp_review_issues i WHERE i.article_id=a.id
 ) k
 WHERE r.content_review OR r.search_review;
GRANT SELECT ON review_candidates TO newsroom;
COMMIT;
