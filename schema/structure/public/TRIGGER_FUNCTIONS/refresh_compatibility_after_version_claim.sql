CREATE FUNCTION public.refresh_compatibility_after_version_claim() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND OLD.build_id <> NEW.build_id) THEN
        PERFORM public.refresh_build_compatibility(OLD.build_id);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        PERFORM public.refresh_build_compatibility(NEW.build_id);
    END IF;
    RETURN NULL;
END;
    $$;

