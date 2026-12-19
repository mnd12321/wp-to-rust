BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required'; END IF;
END$$;

-- This release only supports localhost through a private tunnel. Once enrolled,
-- a missing setting, an empty account list or a restart must not open the desk.
CREATE TABLE IF NOT EXISTS staff_control(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 origin text CHECK(origin IN ('http://localhost:4280','http://localhost:4281'))
);
INSERT INTO staff_control DEFAULT VALUES ON CONFLICT DO NOTHING;
CREATE OR REPLACE FUNCTION staff_lock_origin() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' OR (OLD.origin IS NOT NULL AND NEW.origin IS DISTINCT FROM OLD.origin) THEN
  RAISE EXCEPTION 'Cannot downgrade desk authentication';
 END IF;
 RETURN NEW;
END$$;
CREATE OR REPLACE TRIGGER keep_staff_mode BEFORE UPDATE OR DELETE ON staff_control
 FOR EACH ROW EXECUTE FUNCTION staff_lock_origin();

CREATE TABLE IF NOT EXISTS staff_accounts(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 login text UNIQUE NOT NULL CHECK(login ~ '^[a-z0-9][a-z0-9_.-]{2,47}$'),
 byline text NOT NULL CHECK(length(btrim(byline)) BETWEEN 1 AND 80 AND byline=btrim(byline)),
 role text NOT NULL CHECK(role IN ('admin','editor','author','contributor')),
 own_only boolean NOT NULL DEFAULT false,
 may_delete boolean NOT NULL DEFAULT false,
 active boolean NOT NULL DEFAULT true,
 epoch bigint NOT NULL DEFAULT 1 CHECK(epoch>0),
 CHECK(role<>'contributor' OR NOT may_delete)
);
CREATE TABLE IF NOT EXISTS staff_keys(
 key_hash text PRIMARY KEY CHECK(key_hash ~ '^[0-9a-f]{64}$'),
 account uuid NOT NULL REFERENCES staff_accounts,
 passkey jsonb NOT NULL CHECK(jsonb_typeof(passkey)='object'),
 added_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS staff_key_owner ON staff_keys(account);
CREATE TABLE IF NOT EXISTS staff_invites(
 token_hash text PRIMARY KEY CHECK(token_hash ~ '^[0-9a-f]{64}$'),
 account uuid NOT NULL UNIQUE REFERENCES staff_accounts,
 epoch bigint NOT NULL,
 expires timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS staff_audit(
 at timestamptz NOT NULL DEFAULT clock_timestamp(),
 account uuid REFERENCES staff_accounts,
 action text NOT NULL CHECK(action ~ '^[a-z_]{1,40}$'),
 object_id bigint
);
CREATE INDEX IF NOT EXISTS staff_recent ON staff_audit(at DESC);
CREATE TABLE IF NOT EXISTS article_owners(
 article_id bigint PRIMARY KEY REFERENCES articles,
 account uuid NOT NULL REFERENCES staff_accounts
);
CREATE INDEX IF NOT EXISTS assigned_articles ON article_owners(account,article_id);
CREATE TABLE IF NOT EXISTS media_owners(
 media_id bigint PRIMARY KEY REFERENCES media,
 account uuid NOT NULL REFERENCES staff_accounts
);
CREATE INDEX IF NOT EXISTS assigned_photos ON media_owners(account,media_id);
CREATE TABLE IF NOT EXISTS version_actors(
 article_id bigint NOT NULL,
 rev integer NOT NULL,
 account uuid NOT NULL REFERENCES staff_accounts,
 epoch bigint NOT NULL,
 PRIMARY KEY(article_id,rev),
 FOREIGN KEY(article_id,rev) REFERENCES versions(article_id,rev)
);
ALTER TABLE requests ADD COLUMN IF NOT EXISTS staff_id uuid REFERENCES staff_accounts;
ALTER TABLE requests ADD COLUMN IF NOT EXISTS staff_epoch bigint;
ALTER TABLE articles ADD COLUMN IF NOT EXISTS permission_hold boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS live_assets(
 article_id bigint NOT NULL REFERENCES articles,
 media_id bigint NOT NULL REFERENCES media,
 PRIMARY KEY(article_id,media_id)
);
CREATE INDEX IF NOT EXISTS asset_posts ON live_assets(media_id);
CREATE OR REPLACE VIEW public_assets WITH (security_invoker=true) AS
 SELECT l.* FROM live_assets l JOIN articles a ON a.id=l.article_id
 WHERE a.live IS NOT NULL AND NOT a.in_trash AND a.published_at<=statement_timestamp();
GRANT SELECT ON public_assets TO newsroom;
CREATE OR REPLACE FUNCTION staff_live_assets() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP='UPDATE' AND NEW.live IS NOT DISTINCT FROM OLD.live THEN RETURN NULL; END IF;
 DELETE FROM live_assets WHERE article_id=NEW.id;
 IF NEW.live IS NOT NULL THEN
  INSERT INTO live_assets
   SELECT NEW.id,m.id FROM versions v
    CROSS JOIN LATERAL (
      SELECT v.doc->>'featured' AS image
      UNION SELECT b->>'asset' FROM jsonb_array_elements(v.doc->'blocks') b
    ) x JOIN media m ON m.id=x.image::bigint AND NOT m.wp_source
    WHERE (v.article_id,v.rev)=(NEW.id,NEW.live) ON CONFLICT DO NOTHING;
 END IF;
 RETURN NULL;
END$$;
CREATE OR REPLACE TRIGGER staff_pictures AFTER INSERT OR UPDATE OF live ON articles
 FOR EACH ROW EXECUTE FUNCTION staff_live_assets();
-- A pilot article can reference a generated thumbnail even when the source
-- is an imported post. Match the trigger's live revision rule for every post.
INSERT INTO live_assets
 SELECT v.article_id,m.id FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.live)
 CROSS JOIN LATERAL (SELECT v.doc->>'featured' AS image
  UNION SELECT b->>'asset' FROM jsonb_array_elements(v.doc->'blocks') b) x
 JOIN media m ON m.id=x.image::bigint AND NOT m.wp_source
 ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION staff_changed() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 IF (SELECT origin FROM staff_control WHERE singleton FOR UPDATE) IS NULL THEN
  RAISE EXCEPTION 'Lock the desk before provisioning';
 END IF;
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Disable instead of deleting'; END IF;
 IF TG_OP='UPDATE' THEN
  IF NEW.id<>OLD.id OR NEW.login<>OLD.login THEN RAISE EXCEPTION 'Immutable staff identity'; END IF;
  IF OLD.active AND OLD.role='admin' AND (NOT NEW.active OR NEW.role<>'admin')
     AND NOT EXISTS (SELECT FROM staff_accounts u JOIN staff_keys k ON u.id=k.account
                     WHERE u.id<>OLD.id AND u.active AND u.role='admin')
  THEN RAISE EXCEPTION 'Retain an enrolled administrator'; END IF;
  NEW.epoch:=OLD.epoch+1;
  DELETE FROM staff_invites WHERE account=OLD.id;
  INSERT INTO staff_audit(account,action) VALUES(OLD.id,'policy_changed');
 END IF;
 RETURN NEW;
END$$;
CREATE OR REPLACE TRIGGER account_changed BEFORE INSERT OR UPDATE OR DELETE ON staff_accounts
 FOR EACH ROW EXECUTE FUNCTION staff_changed();
CREATE OR REPLACE FUNCTION staff_key_removed() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 PERFORM id FROM staff_accounts WHERE id=OLD.account FOR UPDATE;
 IF EXISTS (SELECT FROM staff_accounts WHERE id=OLD.account AND active)
    AND NOT EXISTS (SELECT FROM staff_keys WHERE account=OLD.account AND key_hash<>OLD.key_hash)
 THEN RAISE EXCEPTION 'Enroll another passkey first'; END IF;
 UPDATE staff_accounts SET epoch=epoch+1 WHERE id=OLD.account;
 INSERT INTO staff_audit(account,action) VALUES(OLD.account,'key_removed');
 RETURN OLD;
END$$;
CREATE OR REPLACE TRIGGER remove_staff_key BEFORE DELETE ON staff_keys
 FOR EACH ROW EXECUTE FUNCTION staff_key_removed();

CREATE OR REPLACE FUNCTION staff_article(k bigint,owner_key text,can_publish boolean)
 RETURNS boolean LANGUAGE sql STABLE PARALLEL SAFE AS $$
  SELECT owner_key IS NULL OR EXISTS (SELECT FROM article_owners o JOIN articles a ON a.id=o.article_id
    WHERE o.article_id=k AND o.account=owner_key::uuid AND
     (can_publish OR (a.live IS NULL AND a.planned IS NULL AND NOT a.in_trash)))
$$;
CREATE OR REPLACE FUNCTION staff_photo(k bigint,owner_key text)
 RETURNS boolean LANGUAGE sql STABLE PARALLEL SAFE AS $$
  SELECT owner_key IS NULL OR EXISTS(SELECT FROM media WHERE id=k AND wp_source)
    OR EXISTS(SELECT FROM public_assets WHERE media_id=k)
    OR EXISTS(SELECT FROM media_owners WHERE media_id=k AND account=owner_key::uuid)
$$;

-- The caller has no UPDATE permission on accounts. Lock policy rows for the
-- duration of protected writes so a concurrent demotion is never skipped.
CREATE OR REPLACE FUNCTION staff_current(subject text,serial bigint) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF subject IS NULL THEN
  PERFORM FROM staff_control WHERE singleton AND origin IS NULL FOR SHARE;
 ELSE
  PERFORM FROM staff_accounts WHERE id=subject::uuid AND active AND epoch=serial FOR SHARE;
 END IF;
 RETURN FOUND;
END$$;
REVOKE ALL ON FUNCTION staff_current(text,bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION staff_current(text,bigint) TO newsroom;

-- Run only from the DB owner's private terminal. The raw code is returned once.
CREATE OR REPLACE FUNCTION staff_new_invite(who text) RETURNS text
 LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE
 member staff_accounts%ROWTYPE;
 code text:=replace(gen_random_uuid()::text||gen_random_uuid()::text,'-','');
BEGIN
 SELECT * INTO STRICT member FROM staff_accounts WHERE login=who AND active FOR UPDATE;
 DELETE FROM staff_invites WHERE account=member.id;
 INSERT INTO staff_invites VALUES(encode(sha256(convert_to(code,'UTF8')),'hex'),member.id,member.epoch,
  clock_timestamp()+interval '15 minutes');
 INSERT INTO staff_audit(account,action) VALUES(member.id,'invited');
 RETURN code;
END$$;
REVOKE ALL ON FUNCTION staff_new_invite(text) FROM PUBLIC,newsroom;
REVOKE ALL ON FUNCTION staff_live_assets(),staff_changed(),staff_lock_origin(),staff_key_removed() FROM PUBLIC,newsroom;
GRANT SELECT ON staff_control,staff_accounts,article_owners,media_owners,version_actors,live_assets TO newsroom;
REVOKE ALL ON staff_invites,staff_keys FROM newsroom;
GRANT SELECT ON staff_keys TO newsroom;
CREATE OR REPLACE FUNCTION staff_invitation(who text,serial bigint,proof text) RETURNS boolean
 LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT EXISTS (SELECT FROM staff_invites WHERE account=who::uuid AND epoch=serial
                 AND token_hash=proof AND expires>clock_timestamp())
$$;
CREATE OR REPLACE FUNCTION staff_enroll(who text,serial bigint,proof text,signer text,payload jsonb) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF NOT staff_current(who,serial) OR (SELECT count(*) FROM staff_keys WHERE account=who::uuid)>=8
   THEN RETURN false; END IF;
 DELETE FROM staff_invites WHERE account=who::uuid AND epoch=serial AND token_hash=proof AND expires>clock_timestamp();
 IF NOT FOUND THEN RETURN false; END IF;
 INSERT INTO staff_keys(key_hash,account,passkey) VALUES(signer,who::uuid,payload) ON CONFLICT DO NOTHING;
 RETURN FOUND;
END$$;
CREATE OR REPLACE FUNCTION staff_counter(signer text,who text,next_key jsonb,prior_key jsonb) RETURNS boolean
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF (prior_key #- '{cred,counter}' #- '{cred,backup_state}' #- '{cred,backup_eligible}')
    IS DISTINCT FROM (next_key #- '{cred,counter}' #- '{cred,backup_state}' #- '{cred,backup_eligible}')
    OR (next_key #>> '{cred,counter}')::bigint < (prior_key #>> '{cred,counter}')::bigint
    THEN RETURN false; END IF;
 UPDATE staff_keys SET passkey=next_key WHERE key_hash=signer AND account=who::uuid AND passkey=prior_key;
 RETURN FOUND;
END$$;
REVOKE ALL ON FUNCTION staff_invitation(text,bigint,text),staff_enroll(text,bigint,text,text,jsonb),staff_counter(text,text,jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION staff_invitation(text,bigint,text),staff_enroll(text,bigint,text,text,jsonb),staff_counter(text,text,jsonb,jsonb) TO newsroom;
GRANT INSERT ON article_owners,media_owners,version_actors,staff_audit TO newsroom;
COMMIT;
