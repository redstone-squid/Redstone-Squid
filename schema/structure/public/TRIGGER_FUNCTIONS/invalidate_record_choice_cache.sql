CREATE FUNCTION public.invalidate_record_choice_cache() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    transaction_id text := pg_current_xact_id()::text;
BEGIN
    UPDATE public.record_choice_cache
       SET generation = generation + 1, java = NULL, bedrock = NULL,
           invalidated_by = transaction_id
     WHERE invalidated_by IS DISTINCT FROM transaction_id;
    RETURN NULL;
END;
$$;

