-- Offline, one transaction. Only validated object receipts enter COPY.
BEGIN;
SET LOCAL lock_timeout='10s';
SELECT pg_advisory_xact_lock(289222750);
CREATE TEMP TABLE shapes (
 object_key text NOT NULL, sha256 text NOT NULL, byte_count bigint NOT NULL,
 alternate text NOT NULL, alternate_sha text NOT NULL, alternate_size bigint NOT NULL,
 mime text NOT NULL, width integer NOT NULL, height integer NOT NULL,
 PRIMARY KEY(object_key,alternate)
) ON COMMIT DROP;
COPY shapes FROM STDIN;
__SHAPES__
\.
ANALYZE shapes;
CREATE TEMP TABLE pairs ON COMMIT DROP AS
 SELECT DISTINCT a.media_id,b.path_hash original_hash,w.path_hash choice_hash,x.width,x.height
 FROM shapes x
 JOIN media_objects bo USING(object_key,sha256,byte_count)
 JOIN wp_image_routes b ON b.object_key=bo.object_key AND b.mime=x.mime
 JOIN wp_image_owners a ON a.path_hash=b.path_hash AND (a.width,a.height)=(x.width,x.height)
 JOIN media m ON m.id=a.media_id AND m.wp_source
 JOIN wp_image_routes w ON w.path=b.path||'.webp'
 JOIN wp_image_owners z ON z.path_hash=w.path_hash AND z.media_id=a.media_id
      AND z.kind='webp:'||a.kind AND (z.width,z.height)=(x.width,x.height)
 JOIN media_objects wo ON wo.object_key=w.object_key AND wo.byte_count<bo.byte_count
   AND (x.alternate,x.alternate_sha,x.alternate_size)=(wo.object_key,wo.sha256,wo.byte_count)
 WHERE b.mime IN ('image/jpeg','image/png') AND w.mime='image/webp'
   AND (__INCLUDED__)
   AND b.action='keep' AND w.action='keep' AND a.kind<>'original'
   AND (a.kind<>'full' OR (b.path,x.width,x.height)=(m.path,m.width,m.height))
   AND NOT EXISTS (SELECT FROM wp_offloaded o WHERE o.object_key=b.object_key)
   AND NOT EXISTS (SELECT FROM wp_offloaded o WHERE o.object_key=w.object_key);
ALTER TABLE pairs ADD PRIMARY KEY (media_id,original_hash);
ANALYZE pairs;
LOCK TABLE picture_sources IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
 IF EXISTS (SELECT * FROM picture_sources WHERE __REGISTERED__ EXCEPT TABLE pairs) THEN
   RAISE EXCEPTION 'A verified alternative disappeared or changed';
 END IF;
END$$;
CREATE TEMP TABLE counts ON COMMIT DROP AS
 SELECT (SELECT count(*) FROM pairs) wanted,
        (SELECT count(*) FROM pairs JOIN picture_sources USING(media_id,original_hash)) registered;
DO $$
BEGIN
 IF (SELECT wanted>registered FROM counts) THEN
    INSERT INTO picture_sources SELECT * FROM pairs ON CONFLICT DO NOTHING;
 END IF;
END$$;
DO $$BEGIN
 IF EXISTS (TABLE pairs EXCEPT TABLE picture_sources) THEN
   RAISE EXCEPTION 'An alternative was not registered exactly';
 END IF;
END$$;
SELECT wanted,wanted-registered FROM counts;
COMMIT;
