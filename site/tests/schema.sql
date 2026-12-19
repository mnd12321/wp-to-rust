BEGIN;
SET LOCAL ROLE newsroom;
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN RAISE EXCEPTION 'isolated test only'; END IF;
 IF EXISTS (
   SELECT FROM unnest(ARRAY['이전 판','A_%한글','세상🚙','xyx','a\b','']) AS s,
   unnest(ARRAY['전','이전','판전','전 ','_','%','_%','글','界','🚙','상🚙','yx','xx','\','a\']) AS q
   WHERE (reader_short_terms(s) COLLATE "C" @> ARRAY[q]) IS DISTINCT FROM (strpos(s,q)>0)
 ) THEN RAISE EXCEPTION 'short query differs from literal search'; END IF;
 IF has_table_privilege('newsroom','versions','DELETE') OR has_table_privilege('newsroom','versions','UPDATE') THEN RAISE EXCEPTION 'history not immutable';END IF;
 IF has_column_privilege('newsroom','media','digest','UPDATE') OR has_column_privilege('newsroom','media','path','UPDATE') OR has_table_privilege('newsroom','media_objects','UPDATE') THEN RAISE EXCEPTION 'media bytes are mutable';END IF;
 IF has_column_privilege('newsroom','media','wp_source','INSERT') OR has_table_privilege('newsroom','wp_image_routes','INSERT') OR has_table_privilege('newsroom','wp_offloaded','UPDATE') THEN RAISE EXCEPTION 'import authority granted to web worker'; END IF;
 IF has_table_privilege('newsroom','reader_index','UPDATE') OR has_table_privilege('newsroom','reader_authors','INSERT') THEN RAISE EXCEPTION 'web worker may not edit directory or discovery directly'; END IF;
 IF has_table_privilege('newsroom','desk_heads','INSERT') OR has_table_privilege('newsroom','desk_heads','UPDATE') THEN RAISE EXCEPTION 'worker may not change desk cache'; END IF;
 IF has_table_privilege('newsroom','channel_config','INSERT') OR has_table_privilege('newsroom','channel_config','UPDATE') OR has_table_privilege('newsroom','channel_config','DELETE') THEN RAISE EXCEPTION 'web worker may not change publisher configuration'; END IF;
 IF has_table_privilege('newsroom','wp_sitemap_images','INSERT') THEN RAISE EXCEPTION 'image sitemap is immutable'; END IF;
 IF has_table_privilege('newsroom','wp_blocks','INSERT') THEN RAISE EXCEPTION 'source blocks must be read only';END IF;
END$$;
INSERT INTO articles(id) VALUES (20);
INSERT INTO versions(article_id,rev,doc,action) VALUES(20,1,'{"title":"이전 판"}','publish');
UPDATE articles SET head=1, live=1, live_path='/economy/test/', published_at=now() WHERE id=20;
INSERT INTO versions(article_id,rev,doc,action) VALUES(20,2,'{"title":"새 초안"}','save');
UPDATE articles SET head=2 WHERE id=20;
DO $$BEGIN
 IF NOT EXISTS (SELECT FROM desk_items WHERE id=20 AND version=2 AND live=1 AND title='새 초안' AND status='published') THEN RAISE EXCEPTION 'editor projection stale';END IF;
 IF NOT EXISTS (SELECT FROM reader_index WHERE id=20 AND live=1 AND searchable='이전 판' AND section='economy') THEN RAISE EXCEPTION 'search index leaked draft or lost legacy defaults';END IF;
 IF NOT EXISTS (SELECT FROM articles a JOIN versions v ON (v.article_id,v.rev)=(a.id,a.live) WHERE v.doc->>'title'='이전 판' AND a.head=2 AND a.id=20) THEN RAISE EXCEPTION 'draft leaked into live'; END IF;
 BEGIN
    UPDATE articles SET live=3 WHERE id=20;
    RAISE EXCEPTION 'missing revision accepted';
 EXCEPTION WHEN foreign_key_violation THEN NULL;
 END;
END$$;
ROLLBACK;
