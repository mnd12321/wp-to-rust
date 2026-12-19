-- Fragments belong to the two entities in one verified publication, never to the public URL.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
  RAISE EXCEPTION 'Private destination required';
 END IF;
END $$;
ALTER TABLE wp_videos
 ADD COLUMN IF NOT EXISTS article_ref integer CHECK (article_ref>0),
 ADD COLUMN IF NOT EXISTS video_ref integer CHECK (video_ref>0),
 ADD COLUMN IF NOT EXISTS original_keywords boolean;
DO $$BEGIN
 IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='wp_videos'::regclass AND conname='wp_video_refs_complete') THEN
   ALTER TABLE wp_videos ADD CONSTRAINT wp_video_refs_complete CHECK (
    num_nonnulls(article_ref,video_ref,original_keywords)=0 OR
    (num_nonnulls(article_ref,video_ref,original_keywords)=3 AND article_ref<>video_ref));
 END IF;
END$$;
CREATE UNIQUE INDEX IF NOT EXISTS wp_video_article_identity ON wp_videos(article_id) WHERE article_ref IS NOT NULL;
COMMIT;
