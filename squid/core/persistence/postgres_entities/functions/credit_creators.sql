-- The creator each credit belongs to. Credits that belong to nobody have no row.
-- A reviewed creator wins. Otherwise a credit naming a linked Discord or Minecraft ID belongs to that account's creator.
-- `published` is false where only staff and the creator may know.
-- Written as left joins rather than a union so that callers joining on `build_id` read only those builds.
CREATE FUNCTION public.credit_creators(target_build_id bigint DEFAULT NULL)
RETURNS TABLE(build_id bigint, "position" smallint, creator_id integer, public_id uuid, account_id integer, published boolean, name text, role text)
LANGUAGE sql STABLE AS $$
    SELECT c.build_id, c.position, COALESCE(reviewed.id, matched.id), COALESCE(reviewed.public_id, matched.public_id),
        COALESCE(reviewed.account_id, matched.account_id),
        COALESCE(NOT reviewed.hidden, NOT matched.hidden AND i.is_public), c.name, c.role
    FROM public.build_credits c
    LEFT JOIN public.creators reviewed ON reviewed.id = c.creator_id
    LEFT JOIN public.account_identities i ON c.creator_id IS NULL AND c.creator_source = 'automatic'
        AND i.subject = c.subject AND i.provider = CASE c.kind
            WHEN 'discord' THEN 'discord'
            WHEN 'minecraft_java' THEN 'java'
            WHEN 'minecraft_bedrock' THEN 'bedrock'
        END
    LEFT JOIN public.creators matched ON matched.account_id = i.account_id
    WHERE (reviewed.id IS NOT NULL OR matched.id IS NOT NULL)
      AND (target_build_id IS NULL OR c.build_id = target_build_id);
$$;
