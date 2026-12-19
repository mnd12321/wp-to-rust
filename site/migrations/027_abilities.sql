-- No credentials are created. Each opaque service key belongs to one staff account.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'private destination required';
 END IF;
END $$;

CREATE TABLE IF NOT EXISTS ability_keys(
 digest text PRIMARY KEY CHECK(digest ~ '^[0-9a-f]{64}$'),
 issuer uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
 account uuid NOT NULL REFERENCES staff_accounts, epoch bigint NOT NULL CHECK(epoch>0),
 expires timestamptz NOT NULL, disabled boolean NOT NULL DEFAULT false,
 all_posts boolean NOT NULL DEFAULT false, can_write boolean NOT NULL DEFAULT false,
 can_publish boolean NOT NULL DEFAULT false, stocks boolean NOT NULL DEFAULT false,
 CHECK(NOT can_publish OR can_write)
);
REVOKE ALL ON ability_keys FROM public,newsroom;
CREATE OR REPLACE FUNCTION ability_access(k text) RETURNS TABLE(
 issuer text,account text,epoch bigint,byline text,role text,own_only boolean,
 can_write boolean,can_publish boolean,stocks boolean,origin text
) LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT s.issuer::text,a.id::text,a.epoch,a.byline,a.role,
        a.own_only OR a.role IN ('author','contributor') OR NOT s.all_posts,
        s.can_write,s.can_publish AND a.role<>'contributor',s.stocks,c.origin
 FROM public.ability_keys s JOIN public.staff_accounts a ON (a.id,a.epoch)=(s.account,s.epoch)
 JOIN public.staff_control c ON c.singleton AND c.origin IS NOT NULL
 WHERE s.digest=k AND NOT s.disabled AND s.expires>clock_timestamp() AND a.active
 FOR SHARE OF a,s
$$;
REVOKE ALL ON FUNCTION ability_access(text) FROM public;
GRANT EXECUTE ON FUNCTION ability_access(text) TO newsroom;

-- Persist the non-secret issuer id, never the credential or the request payload.
-- A retry after key rotation, staff change or restore must fail closed.
CREATE TABLE IF NOT EXISTS ability_receipts(
 request uuid PRIMARY KEY, issuer uuid NOT NULL, account uuid NOT NULL REFERENCES staff_accounts,
 epoch bigint NOT NULL, input_hash text NOT NULL CHECK(input_hash ~ '^[0-9a-f]{64}$'),
 article_id bigint NOT NULL REFERENCES articles,result jsonb NOT NULL,
 saved timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT,INSERT ON ability_receipts TO newsroom;
COMMIT;
