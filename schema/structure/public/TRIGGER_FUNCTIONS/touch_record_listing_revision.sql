CREATE FUNCTION public.touch_record_listing_revision() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
            UPDATE record_listing_revisions SET revision = gen_random_uuid() WHERE source = TG_TABLE_NAME;
            RETURN NULL;
        END
        $$;

