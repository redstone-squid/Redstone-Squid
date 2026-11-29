CREATE FUNCTION public.reject_title_ledger_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'the title ledger is append-only' USING ERRCODE = '55000';
END;
$$;

