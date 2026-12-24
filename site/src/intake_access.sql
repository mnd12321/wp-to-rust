-- Check the login and non-login function owners on a real socket connection.
WITH principals AS (
 SELECT oid,rolname,rolcanlogin,rolconnlimit,
        rolsuper OR rolreplication OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolinherit AS elevated
 FROM pg_roles WHERE rolname IN ('econ_intake','econ_post_gate','econ_contact_gate')
), expected(owner_name,object_name,action,columns) AS (VALUES
 ('econ_post_gate','articles','SELECT','id live in_trash published_at'),
 ('econ_post_gate','articles','UPDATE','changed_at'),
 ('econ_post_gate','discussion_settings','SELECT','article_id accepting'),
 ('econ_post_gate','discussion_settings','UPDATE','accepting'),
 ('econ_post_gate','reader_comments','SELECT','id article_id parent status attachment posted receipt content'),
 ('econ_post_gate','reader_comments','INSERT','article_id parent content receipt suspect'),
 ('econ_post_gate','reader_comments','UPDATE','version'),
 ('econ_contact_gate','info_pages','SELECT','path contents'),
 ('econ_contact_gate','info_pages','UPDATE','modified'),
 ('econ_contact_gate','inquiries','SELECT','id receipt name email message policy risk received'),
 ('econ_contact_gate','inquiries','INSERT','receipt form name email message policy consent risk state previous delivery due'),
 ('econ_contact_gate','inquiry_events','INSERT','inquiry_id action')
), required AS (
 SELECT owner_name,object_name,action,unnest(string_to_array(columns,' ')) col FROM expected
), objects AS (
 SELECT c.oid,c.relkind,c.relname,n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname NOT IN ('pg_catalog','information_schema')
), granted AS (
 SELECT r.rolname::text owner_name, c.relname::text object_name,a.action,x.attname::text col
 FROM objects c JOIN pg_attribute x ON x.attrelid=c.oid AND x.attnum>0 AND NOT x.attisdropped
 CROSS JOIN principals r CROSS JOIN unnest(ARRAY['SELECT','UPDATE','INSERT','REFERENCES']) a(action)
 WHERE c.nspname='public' AND c.relkind IN ('v','r','p','m','f')
 AND has_column_privilege(r.oid,c.oid,x.attnum,a.action)
), allowed(name,owner_name,signature,body) AS (VALUES
 ('respond','econ_post_gate','intake.respond(uuid,bigint,bigint,text,text)','32fefb0e265cf689f7728b88a698925e7cced422b09af9060206b6930d7fe70f'),
 ('contact','econ_contact_gate','intake.contact(uuid,integer,text,text,text,boolean,text,text)','8b1a56ac428bfef6dba07437dfc85c92f8913a721196049c376dd65b423b221a')
), methods AS (
 SELECT p.* FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND has_function_privilege(p.oid,'EXECUTE')
)
SELECT current_database()='econdev' AND session_user='econ_intake' AND session_user=current_user
 AND current_setting('listen_addresses')='' AND current_setting('search_path')='pg_catalog'
 AND current_schemas(false)=ARRAY['pg_catalog']::name[]
 AND current_setting('statement_timeout')='6s' AND current_setting('lock_timeout')='2s'
 AND current_setting('idle_in_transaction_session_timeout')='6s'
 AND (SELECT count(*)=3 AND bool_and(NOT elevated AND rolcanlogin=(rolname='econ_intake')
       AND (NOT rolcanlogin OR rolconnlimit=4)) FROM principals)
 AND NOT EXISTS(SELECT FROM principals r JOIN pg_auth_members m ON m.member=r.oid OR m.roleid=r.oid)
 AND NOT EXISTS(SELECT FROM principals r WHERE has_database_privilege(r.oid,current_database(),'TEMP,CREATE'))
 AND NOT EXISTS(SELECT FROM principals r WHERE
       has_database_privilege(r.oid,current_database(),'CONNECT') <> r.rolcanlogin
       OR NOT has_schema_privilege(r.oid,'intake','USAGE')
       OR has_schema_privilege(r.oid,'public','USAGE') = r.rolcanlogin)
 AND NOT EXISTS(SELECT FROM pg_namespace n, LATERAL aclexplode(coalesce(n.nspacl,acldefault('n',n.nspowner))) a
       WHERE n.nspname='intake' AND (n.nspowner<>'postgres'::regrole OR
            (a.grantee<>n.nspowner AND (a.grantee NOT IN (SELECT oid FROM principals)
             OR a.privilege_type<>'USAGE' OR a.is_grantable))))
 AND NOT EXISTS(SELECT FROM pg_namespace n CROSS JOIN principals r WHERE
       has_schema_privilege(r.oid,n.oid,'CREATE') OR
       (n.nspname NOT IN ('pg_catalog','information_schema','intake')
         AND (n.nspname<>'public' OR r.rolname='econ_intake') AND has_schema_privilege(r.oid,n.oid,'USAGE')))
 AND NOT EXISTS(SELECT FROM objects c CROSS JOIN principals r WHERE c.relkind IN ('v','r','p','m','f')
     AND (has_table_privilege(r.oid,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,SELECT,TRIGGER,MAINTAIN')
       OR (c.nspname<>'public' AND has_any_column_privilege(r.oid,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))))
 AND NOT EXISTS((TABLE required EXCEPT TABLE granted) UNION ALL (TABLE granted EXCEPT TABLE required))
 AND NOT EXISTS(SELECT FROM objects c CROSS JOIN principals r WHERE CASE WHEN c.relkind='S' THEN
     has_sequence_privilege(r.oid,c.oid,'SELECT,UPDATE') OR
     has_sequence_privilege(r.oid,c.oid,'USAGE') IS DISTINCT FROM
       (c.nspname='public' AND ((c.relname='comment_id' AND r.rolname='econ_post_gate') OR
        (c.relname IN ('inquiries_id_seq','inquiry_events_id_seq') AND r.rolname='econ_contact_gate')))
     ELSE false END)
 AND NOT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
     CROSS JOIN principals r WHERE n.nspname NOT IN ('pg_catalog','information_schema')
       AND NOT r.rolcanlogin AND p.proowner<>r.oid AND has_function_privilege(r.oid,p.oid,'EXECUTE'))
 AND (SELECT count(*) FROM methods)=2
 AND (SELECT count(*) FROM methods p JOIN allowed f
      ON p.pronamespace='intake'::regnamespace AND
         f.signature='intake.'||p.proname||'('||replace(oidvectortypes(p.proargtypes),' ','')||')'
      WHERE p.proowner=to_regrole(f.owner_name) AND p.proname=f.name
        AND p.prolang=(SELECT oid FROM pg_language WHERE lanname='plpgsql')
        AND NOT p.proisstrict AND p.provolatile='v' AND NOT p.proleakproof AND p.proparallel='u'
        AND p.prosecdef AND p.prokind='f' AND p.prorettype='int4'::regtype AND NOT p.proretset
        AND p.proconfig=ARRAY['search_path=pg_catalog, pg_temp','lock_timeout=2s']
        AND encode(sha256(convert_to(p.prosrc,'UTF8')),'hex')=f.body
        AND NOT EXISTS(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
          WHERE a.grantee NOT IN (p.proowner,current_user::regrole) OR a.is_grantable))=2;
