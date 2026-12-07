CREATE FUNCTION public.reject_build_history_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_RELID = 'public.build_history_states'::regclass AND TG_OP = 'UPDATE'
        AND pg_trigger_depth() > 1 AND current_setting('squid.redacting_build_history', true) = 'true'
    THEN
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'build history is append-only' USING ERRCODE = '55000';
END;
$$;

