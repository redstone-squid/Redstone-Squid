CREATE FUNCTION public.redact_build_history_credits(snapshot jsonb, target_account integer, known_credits jsonb)
    RETURNS jsonb
    LANGUAGE sql STABLE STRICT
    AS $$
WITH credits AS (
    SELECT credit, position,
        public.build_history_credit_names_account(credit, target_account)
        OR (
            COALESCE(credit->>'creator_id', credit->>'account_id') IS NULL
            AND credit->>'credit_id' IS NOT NULL
            AND known_credits @> jsonb_build_array(jsonb_build_array(credit->'credit_id', credit->'name'))
        ) AS redact
    FROM jsonb_array_elements(snapshot->'credits') WITH ORDINALITY AS item(credit, position)
), sections AS (
    SELECT 'credits' AS key, jsonb_agg(
        CASE WHEN redact THEN jsonb_build_object('name', 'Deleted account', 'kind', 'name', 'role', credit->'role')
             WHEN credit->'proposed_account_id' = to_jsonb(target_account)
                 OR (credit->>'proposed_creator_id')::integer IN (SELECT public.account_creator_ids(target_account))
             THEN credit - 'proposed_account_id' - 'proposed_creator_id'
             ELSE credit END ORDER BY position
    ) AS value
    FROM credits
    UNION ALL
    SELECT 'creators', jsonb_agg(
        CASE WHEN creator->'account_id' = to_jsonb(target_account)
                 OR (creator->>'creator_id')::integer IN (SELECT public.account_creator_ids(target_account)) OR (
                COALESCE(creator->>'creator_id', creator->>'account_id') IS NULL AND EXISTS (
                    SELECT 1 FROM credits
                    WHERE redact AND credit->>'alias_id' = creator->>'alias_id'
                )
             )
             THEN '{"name": "Deleted account"}'::jsonb
             ELSE creator END ORDER BY position
    )
    FROM jsonb_array_elements(snapshot->'creators') WITH ORDINALITY AS item(creator, position)
)
SELECT snapshot || COALESCE(jsonb_object_agg(key, value) FILTER (WHERE value IS NOT NULL), '{}'::jsonb)
FROM sections;
$$;
