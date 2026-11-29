CREATE FUNCTION public.refresh_tag_translation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    -- Reuse the tag edit triggers that refresh builds, records, search and Discord.
    UPDATE public.tag_definitions SET updated_at = now()
    WHERE id IN (OLD.tag_id, NEW.tag_id);
    RETURN NULL;
END;
$$;

