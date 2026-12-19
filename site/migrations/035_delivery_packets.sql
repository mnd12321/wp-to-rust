BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;

-- Never store a credential, full request body or response. Legacy receipt
-- rows and preflight rejections lack a packet.
ALTER TABLE delivery_attempts
 ADD COLUMN IF NOT EXISTS packet_id uuid,
 ADD COLUMN IF NOT EXISTS packet_position smallint,
 ADD COLUMN IF NOT EXISTS packet_size smallint,
 ADD COLUMN IF NOT EXISTS request_digest text;
DO $$BEGIN
 IF NOT EXISTS(SELECT FROM pg_constraint WHERE conrelid='delivery_attempts'::regclass
               AND conname='delivery_packet_fields') THEN
     ALTER TABLE delivery_attempts ADD CONSTRAINT delivery_packet_fields CHECK(
       num_nonnulls(packet_id,packet_position,packet_size,request_digest)=0 OR
       (num_nonnulls(packet_id,packet_position,packet_size,request_digest)=4 AND
        packet_size BETWEEN 1 AND 80 AND packet_position BETWEEN 1 AND packet_size
        AND request_digest ~ '^[0-9a-f]{64}$'));
 END IF;
END$$;
CREATE UNIQUE INDEX IF NOT EXISTS one_packet_position
 ON delivery_attempts(packet_id,packet_position) WHERE packet_id IS NOT NULL;
COMMIT;
