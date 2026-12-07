"""Redact historical build credits when their account is deleted."""

from alembic import op

revision = "a490ea4fe624"
down_revision = "3fc73c87d193"
branch_labels = None
depends_on = None

_CREDIT_OWNERSHIP = """
CREATE FUNCTION public.build_history_credit_names_account(credit jsonb, target_account integer) RETURNS boolean
    LANGUAGE sql STABLE
    AS $$
SELECT COALESCE(credit->'account_id' = to_jsonb(target_account), false) OR EXISTS (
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
"""
_REDACT_CREDITS = """
CREATE FUNCTION public.redact_build_history_credits(snapshot jsonb, target_account integer, known_credits jsonb)
    RETURNS jsonb
    LANGUAGE sql STABLE STRICT
    AS $$
WITH credits AS (
    SELECT credit, position,
        public.build_history_credit_names_account(credit, target_account)
        OR (
            credit->>'account_id' IS NULL
            AND credit->>'credit_id' IS NOT NULL
            AND known_credits @> jsonb_build_array(jsonb_build_array(credit->'credit_id', credit->'name'))
        ) AS redact
    FROM jsonb_array_elements(snapshot->'credits') WITH ORDINALITY AS item(credit, position)
), sections AS (
    SELECT 'credits' AS key, jsonb_agg(
        CASE WHEN redact THEN jsonb_build_object('name', 'Deleted account', 'kind', 'name', 'role', credit->'role')
             WHEN credit->'proposed_account_id' = to_jsonb(target_account) THEN credit - 'proposed_account_id'
             ELSE credit END ORDER BY position
    ) AS value
    FROM credits
    UNION ALL
    SELECT 'creators', jsonb_agg(
        CASE WHEN creator->'account_id' = to_jsonb(target_account) OR (
                creator->>'account_id' IS NULL AND EXISTS (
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
"""
_REDACT_HISTORY = """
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
"""
_IMMUTABLE = """
CREATE OR REPLACE FUNCTION public.reject_build_history_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'build history is append-only' USING ERRCODE = '55000';
END;
$$;

"""
_ALLOW_REDACTION = """
CREATE OR REPLACE FUNCTION public.reject_build_history_mutation() RETURNS trigger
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

"""


def upgrade() -> None:
    op.execute(_CREDIT_OWNERSHIP)
    op.execute(_REDACT_CREDITS)
    op.execute(_REDACT_HISTORY)
    op.execute(_ALLOW_REDACTION)
    op.execute(
        "CREATE TRIGGER accounts_redact_build_history AFTER UPDATE OF deleted_at ON public.accounts "
        "FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL) "
        "EXECUTE FUNCTION public.redact_deleted_account_build_history()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER accounts_redact_build_history ON public.accounts")
    op.execute(_IMMUTABLE)
    op.execute("DROP FUNCTION public.redact_deleted_account_build_history()")
    op.execute("DROP FUNCTION public.redact_build_history_credits(jsonb, integer, jsonb)")
    op.execute("DROP FUNCTION public.build_history_credit_names_account(jsonb, integer)")
