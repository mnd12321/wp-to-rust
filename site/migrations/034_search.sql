-- pg_trgm has no complete trigram for an unanchored one- or two-character
-- substring. Index literal characters and adjacent pairs of the normalized
-- public text. Drafts never enter reader_index.
BEGIN;
SET LOCAL lock_timeout='5s';
DO $$BEGIN
 IF current_database()<>'econdev' OR current_setting('listen_addresses')<>'' THEN
   RAISE EXCEPTION 'Isolated database required'; END IF;
END$$;

-- Expanding a whole article is expensive. Cost this as a set of character
-- operations so even common terms use the GIN posting list, not a row scan.
CREATE OR REPLACE FUNCTION reader_short_terms(input text) RETURNS text[]
 LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE COST 2000 SET search_path=pg_catalog AS $$
 SELECT ARRAY(
   SELECT DISTINCT term COLLATE "C" FROM (
     SELECT unnest(ARRAY[ch,ch||lead(ch,1,'') OVER (ORDER BY i)]) AS term
       FROM unnest(string_to_array(input,NULL)) WITH ORDINALITY AS u(ch,i)
   ) terms
 )
$$;
-- Inputs are already case-folded and NFC-normalized. Compare keys literally
-- rather than sorting each tiny substring according to the server locale.
CREATE INDEX IF NOT EXISTS reader_short_match ON reader_index
 USING gin (reader_short_terms(searchable) COLLATE "C");
-- Avoid expanding every document again when analyzing unrelated reader columns.
ALTER INDEX reader_short_match ALTER COLUMN 1 SET STATISTICS 0;
COMMIT;
