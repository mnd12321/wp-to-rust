BEGIN;
CREATE UNIQUE INDEX IF NOT EXISTS media_thumb ON media(thumb);
CREATE OR REPLACE VIEW media_rows WITH (security_invoker=true) AS
 SELECT id, created_at, lower(filename||' '||alt||' '||caption||' '||credit||' '||description) AS searchable,
 jsonb_build_object('id',id,'filename',filename,'url',path,'thumb',thumb,'mime',mime,
 'width',width,'height',height,'alt',alt,'credit',credit,'caption',caption,
 'description',description,'version',version,'createdAt',created_at) AS item FROM media;
GRANT SELECT ON media_rows TO newsroom;
COMMIT;
