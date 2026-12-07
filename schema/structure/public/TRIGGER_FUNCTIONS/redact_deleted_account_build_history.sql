CREATE FUNCTION public.redact_deleted_account_build_history() RETURNS trigger
    LANGUAGE plpgsql
    SET "squid.redacting_build_history" TO 'true'
    AS $$
DECLARE
    known_credits jsonb;
BEGIN
    -- Earlier states may record the same credit and name before it was linked.
    SELECT COALESCE(jsonb_agg(DISTINCT jsonb_build_array(credit->'credit_id', credit->'name')), '[]'::jsonb)
    INTO known_credits
    FROM (
        SELECT snapshot FROM public.build_history_states
        UNION ALL
        SELECT before_snapshot FROM public.build_edit_pending WHERE transaction_id = txid_current()
    ) AS states
    CROSS JOIN LATERAL jsonb_array_elements(states.snapshot->'credits') AS item(credit)
    WHERE credit->>'credit_id' IS NOT NULL AND public.build_history_credit_names_account(credit, NEW.id);

    WITH redactions AS MATERIALIZED (
        SELECT id, snapshot, public.redact_build_history_credits(snapshot, NEW.id, known_credits) AS redacted
        FROM public.build_history_states
    )
    UPDATE public.build_history_states AS state SET snapshot = redactions.redacted
    FROM redactions
    WHERE state.id = redactions.id AND state.snapshot = redactions.snapshot
        AND redactions.snapshot IS DISTINCT FROM redactions.redacted;

    -- The editing scope can still append its before-state at commit.
    UPDATE public.build_edit_pending
    SET before_snapshot = public.redact_build_history_credits(before_snapshot, NEW.id, known_credits)
    WHERE transaction_id = txid_current() AND before_snapshot IS NOT NULL;

    RETURN NULL;
END;
$$;

