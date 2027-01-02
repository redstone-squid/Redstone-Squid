-- An account's creator and those merged into it.
CREATE FUNCTION public.account_creator_ids(target_account integer) RETURNS SETOF integer
    LANGUAGE sql STABLE
    AS $$
SELECT c.id FROM public.creators c WHERE c.account_id = target_account
UNION ALL
SELECT merged.id FROM public.creators c JOIN public.creators merged ON merged.merged_into_id = c.id
WHERE c.account_id = target_account;
$$;
