CREATE FUNCTION public.bump_collection_membership_revision() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    UPDATE collections SET revision = revision + 1, updated_at = now()
    WHERE id = OLD.collection_id;
    RETURN NULL;
END;
$$;

