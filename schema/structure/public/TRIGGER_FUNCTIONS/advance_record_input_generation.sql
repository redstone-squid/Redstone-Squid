CREATE FUNCTION public.advance_record_input_generation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
            UPDATE public.record_input_generations SET generation = generation + 1
            WHERE build_kind = NEW.build_kind;
            RETURN NULL;
        END;
        $$;

