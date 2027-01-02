-- The creator each credit belongs to, after merges. Credits that belong to nobody have no row.
-- A reviewed creator wins, then the account that linked the credit's Discord or Minecraft ID, then a creator known by that ID.
-- `published` is false where only staff and the creator may know.
-- Written as left joins rather than a union so that callers joining on `build_id` read only those builds.
CREATE FUNCTION public.credit_creators(target_build_id bigint DEFAULT NULL)
RETURNS TABLE(build_id bigint, "position" smallint, creator_id integer, public_id uuid, account_id integer, published boolean, name text, role text)
LANGUAGE sql STABLE AS $$
    SELECT c.build_id, c.position, person.id, person.public_id, person.account_id,
        NOT person.hidden AND NOT person.provisional
            AND (c.creator_id IS NOT NULL OR COALESCE(i.is_public, h.is_public)),
        c.name, c.role
    FROM public.build_credits c
    LEFT JOIN public.account_identities i ON c.creator_id IS NULL AND c.creator_source = 'automatic'
        AND i.subject = c.subject AND i.provider = c.kind
    LEFT JOIN public.creators linked ON linked.account_id = i.account_id
    LEFT JOIN public.creator_handles h ON c.creator_id IS NULL AND c.creator_source = 'automatic'
        AND i.id IS NULL AND h.stable_id = c.subject AND h.platform = c.kind
    JOIN public.creators named ON named.id = COALESCE(c.creator_id, linked.id, h.creator_id)
    JOIN public.creators person ON person.id = COALESCE(named.canonical_id, named.id)
    WHERE target_build_id IS NULL OR c.build_id = target_build_id;
$$;
