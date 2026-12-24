-- Apply after the separate reader schema, only in an isolated form rehearsal.
-- Two principals own the entry points. No application login can assume either role.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout='4s';
SET LOCAL search_path=pg_catalog;
DO $$BEGIN
 IF current_database()<>'econdev' OR current_user<>'postgres'
    OR current_setting('listen_addresses')<>''
    OR to_regrole('econ_reader') IS NULL OR to_regnamespace('reader') IS NULL
    OR has_database_privilege('econ_reader',current_database(),'TEMP,CREATE')
    OR EXISTS(SELECT FROM pg_roles WHERE rolname IN ('econ_intake','econ_post_gate','econ_contact_gate'))
    OR EXISTS(SELECT FROM public.staff_accounts) OR EXISTS(SELECT FROM public.inquiries)
    OR EXISTS(SELECT FROM public.wp_imports)
 THEN RAISE EXCEPTION 'Requires the synthetic role rehearsal'; END IF;
END$$;
CREATE ROLE econ_intake LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 4;
CREATE ROLE econ_post_gate NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
CREATE ROLE econ_contact_gate NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
ALTER ROLE econ_intake SET search_path=pg_catalog;
ALTER ROLE econ_intake SET statement_timeout='6s';
ALTER ROLE econ_intake SET lock_timeout='2s';
ALTER ROLE econ_intake SET idle_in_transaction_session_timeout='6s';
ALTER ROLE econ_intake SET jit=off;
GRANT CONNECT ON DATABASE econdev TO econ_intake;
CREATE SCHEMA intake;
REVOKE ALL ON SCHEMA intake FROM PUBLIC;
GRANT USAGE ON SCHEMA intake TO econ_intake;
GRANT USAGE,CREATE ON SCHEMA intake TO econ_post_gate,econ_contact_gate;
GRANT USAGE ON SCHEMA public TO econ_post_gate,econ_contact_gate;
ALTER DEFAULT PRIVILEGES FOR ROLE econ_post_gate REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE econ_contact_gate REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

-- FOR SHARE needs UPDATE on one column. Confine this privilege to the
-- non-login owners of the fixed SQL. No UPDATE is issued by either function.
GRANT SELECT(id,live,in_trash,published_at),UPDATE(changed_at) ON public.articles TO econ_post_gate;
GRANT SELECT(article_id,accepting),UPDATE(accepting) ON public.discussion_settings TO econ_post_gate;
GRANT SELECT(id,article_id,parent,status,attachment,posted,receipt,content),
      INSERT(article_id,parent,content,receipt,suspect),UPDATE(version)
 ON public.reader_comments TO econ_post_gate;
GRANT USAGE ON SEQUENCE public.comment_id TO econ_post_gate;
GRANT SELECT(path,contents),UPDATE(modified) ON public.info_pages TO econ_contact_gate;
GRANT SELECT(id,receipt,name,email,message,policy,risk,received),
 INSERT(receipt,form,name,email,message,policy,consent,risk,state,previous,delivery,due)
 ON public.inquiries TO econ_contact_gate;
GRANT INSERT(inquiry_id,action) ON public.inquiry_events TO econ_contact_gate;
GRANT USAGE ON SEQUENCE public.inquiries_id_seq,public.inquiry_events_id_seq TO econ_contact_gate;

SET LOCAL ROLE econ_post_gate;
CREATE FUNCTION intake.respond(token uuid, story bigint, reply bigint, body text, trap text)
 RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER
 SET search_path=pg_catalog,pg_temp SET lock_timeout='2s' AS $$
DECLARE
 msg text; accepted boolean; allowed boolean; ancestor bigint;
BEGIN
 IF session_user<>'econ_intake' OR token IS NULL OR story IS NULL OR reply IS NULL
    OR body IS NULL OR trap IS DISTINCT FROM '' OR story<=0 OR reply<0
    OR substr(token::text,15,1)<>'4' OR substr(token::text,20,1) NOT IN ('8','9','a','b')
    OR octet_length(body)>4096 THEN RETURN 422; END IF;
 msg:=btrim(body,E' \n\t\r');
 IF octet_length(msg) NOT BETWEEN 1 AND 300 OR msg !~ '[[:alnum:]]'
    OR translate(msg,E'\n\t','') ~ '[[:cntrl:]]'
    OR msg ~* '[a-z0-9_.+-]+@[a-z0-9.-]+[.][a-z]{2,}|(^|[^0-9])01[016789][ .-]?[0-9]{3,4}[ .-]?[0-9]{4}($|[^0-9])|(^|[^0-9])([0-9]{1,3}[.]){3}[0-9]{1,3}($|[^0-9])'
 THEN RETURN 422; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(token::text,1));
 SELECT c.article_id=story AND c.parent IS NOT DISTINCT FROM nullif(reply,0) AND c.content=msg
   INTO accepted FROM public.reader_comments c WHERE c.receipt=token;
 IF FOUND THEN RETURN CASE WHEN accepted THEN 202 ELSE 409 END; END IF;
 PERFORM 1 FROM public.articles a WHERE a.id=story AND a.live IS NOT NULL
   AND NOT a.in_trash AND a.published_at<=statement_timestamp() FOR SHARE;
 IF NOT FOUND THEN RETURN 404; END IF;
 SELECT d.accepting INTO allowed FROM public.discussion_settings d WHERE d.article_id=story FOR SHARE;
 IF FOUND AND NOT allowed THEN RETURN 403; END IF;
 IF reply<>0 THEN
   SELECT c.parent INTO ancestor FROM public.reader_comments c WHERE c.id=reply AND c.article_id=story
      AND c.status='approved' AND c.attachment IS NULL FOR SHARE;
   IF NOT FOUND THEN RETURN 422; END IF;
   IF ancestor IS NOT NULL THEN
     PERFORM 1 FROM public.reader_comments c WHERE c.id=ancestor AND c.article_id=story AND c.parent IS NULL
       AND c.status='approved' AND c.attachment IS NULL FOR SHARE;
     IF NOT FOUND THEN RETURN 422; END IF;
   END IF;
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(story::text,2));
 IF (SELECT count(*) FROM public.reader_comments c
       WHERE c.article_id=story AND c.receipt IS NOT NULL AND c.posted>statement_timestamp()-interval '1 minute')>=100
 THEN RETURN 429; END IF;
 INSERT INTO public.reader_comments(article_id,parent,content,receipt,suspect)
    VALUES(story,nullif(reply,0),msg,token,msg ~* 'https?://|www[.]');
 RETURN 202;
END$$;
RESET ROLE;

SET LOCAL ROLE econ_contact_gate;
CREATE FUNCTION intake.contact(token uuid, form_id integer, sender text, address text, body text,
  agreed boolean, approved_policy text, trap text)
 RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER
 SET search_path=pg_catalog,pg_temp SET lock_timeout='2s' AS $$
DECLARE
 label text; msg text; kind text; accepted boolean; policy_text text; created bigint;
BEGIN
 IF session_user<>'econ_intake' OR token IS NULL OR form_id IS DISTINCT FROM 3
    OR agreed IS DISTINCT FROM true OR sender IS NULL OR address IS NULL OR body IS NULL
    OR approved_policy IS NULL OR trap IS NULL OR approved_policy !~ '^[0-9a-f]{64}$'
    OR substr(token::text,15,1)<>'4' OR substr(token::text,20,1) NOT IN ('8','9','a','b')
    OR octet_length(trap)>512 OR length(sender)>100 OR length(body)>5000
    OR octet_length(address)>254 OR octet_length(split_part(address,'@',1)) NOT BETWEEN 1 AND 64
    OR address !~* '^[a-z0-9.!#$%&''*+/=?^_`{|}~-]+@example[.]test$'
    OR octet_length(address)<>length(address) OR address ~ '^[.]|[.][.]|[.]@'
    OR sender ~ '[[:cntrl:]]' OR translate(body,E'\n\r\t','') ~ '[[:cntrl:]]'
 THEN RETURN 422; END IF;
 label:=btrim(sender,E' \t\r\n'); msg:=btrim(body,E' \t\r\n');
 IF label !~ '[^[:space:]]' OR msg !~ '[^[:space:]]'
    OR (label||' '||msg) ~* '[a-z0-9_.+-]+@[a-z0-9.-]+[.][a-z]{2,}|(^|[^0-9])01[016789][ .-]?[0-9]{3,4}[ .-]?[0-9]{4}($|[^0-9])'
 THEN RETURN 422; END IF;
 kind:=CASE WHEN trap ~ '[^[:space:]]' THEN 'trap'
            WHEN (length(msg)-length(replace(msg,'://','')))>=9 THEN 'links' ELSE 'clear' END;
 PERFORM pg_advisory_xact_lock(56379231);
 SELECT i.name=label AND i.email=address AND i.message=msg AND i.policy=approved_policy AND i.risk=kind
   INTO accepted FROM public.inquiries i WHERE i.receipt=token;
 IF FOUND THEN RETURN CASE WHEN accepted THEN 202 ELSE 409 END; END IF;
 SELECT p.contents->>'consent' INTO policy_text FROM public.info_pages p WHERE p.path='/contact/' FOR SHARE;
 IF NOT FOUND THEN RETURN 404; END IF;
 IF coalesce(policy_text,'')='' OR encode(sha256(convert_to(policy_text,'UTF8')),'hex')<>approved_policy
 THEN RETURN 409; END IF;
 IF (SELECT count(*) FILTER(WHERE lower(i.email)=lower(address))>=5 OR
            count(*) FILTER(WHERE i.received>=statement_timestamp()-interval '1 minute')>=80
        FROM public.inquiries i WHERE i.received>=statement_timestamp()-interval '15 minutes')
 THEN RETURN 429; END IF;
 INSERT INTO public.inquiries(receipt,form,name,email,message,policy,consent,risk,state,previous,delivery,due)
 VALUES(token,3,label,address,msg,approved_policy,true,kind,
    CASE WHEN kind='clear' THEN 'pending' ELSE 'spam' END, CASE WHEN kind<>'clear' THEN 'pending' END,
    CASE WHEN kind='clear' THEN 'queued' ELSE 'held' END, CASE WHEN kind='clear' THEN clock_timestamp() END)
 RETURNING id INTO created;
 INSERT INTO public.inquiry_events(inquiry_id,action) VALUES(created,'receive');
 IF kind<>'clear' THEN
   INSERT INTO public.inquiry_events(inquiry_id,action) VALUES(created,'spam');
 END IF;
 RETURN 202;
END$$;
RESET ROLE;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA intake FROM PUBLIC;
REVOKE CREATE ON SCHEMA intake FROM econ_post_gate,econ_contact_gate;
GRANT EXECUTE ON FUNCTION intake.respond(uuid,bigint,bigint,text,text),
 intake.contact(uuid,integer,text,text,text,boolean,text,text) TO econ_intake;
COMMIT;
