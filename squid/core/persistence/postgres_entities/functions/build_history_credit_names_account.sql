-- States from before creators were split from accounts hold `account_id` instead of `creator_id`.
CREATE FUNCTION public.build_history_credit_names_account(credit jsonb, target_account integer) RETURNS boolean
    LANGUAGE sql STABLE
    AS $$
SELECT COALESCE(credit->'account_id' = to_jsonb(target_account), false)
OR (credit->>'creator_id')::integer IN (SELECT public.account_creator_ids(target_account))
OR EXISTS (
    SELECT 1 FROM public.account_identities AS identity
    WHERE identity.account_id = target_account
      AND identity.subject = credit->>'subject'
      AND identity.provider = CASE credit->>'kind'
          WHEN 'discord' THEN 'discord'
          WHEN 'minecraft_java' THEN 'java'
          WHEN 'minecraft_bedrock' THEN 'bedrock'
      END
);
$$;
