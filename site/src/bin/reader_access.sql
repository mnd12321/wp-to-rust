-- Checked on the process's actual peer connection, before routing a request.
SELECT current_database()='econdev' AND current_user='econ_reader' AND session_user=current_user
 AND current_setting('default_transaction_read_only')='on'
 AND current_setting('listen_addresses')='' AND current_schemas(false)=ARRAY['pg_catalog','reader']::name[]
 AND NOT EXISTS(SELECT FROM pg_namespace n WHERE
       has_schema_privilege(n.oid,'CREATE') OR
       (n.nspname NOT IN ('pg_catalog','reader','information_schema') AND has_schema_privilege(n.oid,'USAGE')))
 AND NOT has_database_privilege(current_database(),'TEMP,CREATE')
 AND (SELECT NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)
      FROM pg_roles WHERE rolname=current_user)
 AND NOT EXISTS(SELECT FROM pg_auth_members WHERE member=current_user::regrole)
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND c.relkind IN ('r','p','v','m','f') AND
       (has_table_privilege(c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN') OR
        has_any_column_privilege(c.oid,'UPDATE,INSERT,REFERENCES') OR
        (n.nspname<>'reader' OR c.relkind<>'v' OR c.relowner<>'econ_projection'::regrole
          OR (c.relname IN ('articles','versions','published','paths','reader_redirects','public_index','reader_tags',
                'wp_imports','wp_search_reference','wp_figure_blocks','wp_videos','feed_rules','wp_sitemap_images',
                'public_assets','media','media_variants','media_objects','discussion_settings','visible_comments',
                'reader_comments','attachment_discussions')
              AND NOT coalesce(c.reloptions @> ARRAY['security_barrier=true'],false))) AND has_any_column_privilege(c.oid,'SELECT')))
 AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND CASE WHEN c.relkind='S'
       THEN has_sequence_privilege(c.oid,'SELECT,UPDATE,USAGE') ELSE false END)
 AND (SELECT array_agg(c.relname::text ORDER BY c.relname COLLATE "C") FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='reader' AND c.relkind='v' AND has_any_column_privilege(c.oid,'SELECT'))
      =ARRAY['articles','attachment_discussions','channel_config','discussion_settings','feed_rules',
          'info_location','info_pages','media','media_objects','media_variants',
          'paths','picture_sources','public_assets','public_index','public_videos',
          'published','publisher_identity','reader_authors','reader_comments','reader_freshness',
          'reader_redirects','reader_tags','resolved_variants','sitemap_byline','sitemap_entries',
          'versions','video_files','visible_comments','wp_figure_blocks','wp_image_routes',
          'wp_imports','wp_offloaded','wp_recovered','wp_search_reference','wp_sitemap_images',
          'wp_static_responses','wp_videos']
 AND (SELECT array_agg(n.nspname||'.'||p.proname ORDER BY n.nspname COLLATE "C",p.proname COLLATE "C")
      FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema')
       AND has_function_privilege(p.oid,'EXECUTE'))
      =ARRAY['reader.reader_short_terms','reader.sitemap_assets','reader.sitemap_news']
