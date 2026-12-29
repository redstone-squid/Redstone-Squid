"""Remove log deletion votes, with their ballots, settings and permission.

Open votes end without a result and the bot deletes their cards, whose controls no
longer work. Finished cards stay in Discord as they are; the bot stops tracking them.
The downgrade restores the tables and default settings, but none of the deleted rows.

Revision ID: 3c9e58d1f0b7
Revises: b4d07c19e5a2
Create Date: 2026-12-29 22:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3c9e58d1f0b7"
down_revision: str | Sequence[str] | None = "b4d07c19e5a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False

_KIND_CHECKS = ("vote_sessions", "guild_vote_emojis", "guild_vote_role_weights")
_SUBTYPE_CHECKS = "public.vote_sessions_kind_subtype_check, public.delete_log_vote_sessions_kind_subtype_check"

_SESSION_COMMENT = "A voting session for a build review or a generic poll."
_PREVIOUS_SESSION_COMMENT = "A voting session for builds, log deletions, or generic polls."

_ENFORCE_SUBTYPE = """
CREATE OR REPLACE FUNCTION public.enforce_vote_session_kind_subtype() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_ids bigint[];
    target_id bigint;
    session_kind text;
    build_count integer;
    generic_count integer;
BEGIN
    IF TG_TABLE_NAME = 'vote_sessions' THEN
        target_ids := ARRAY[CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END];
        IF TG_OP = 'UPDATE' AND OLD.id IS DISTINCT FROM NEW.id THEN
            target_ids := array_append(target_ids, OLD.id);
        END IF;
    ELSE
        target_ids := ARRAY[
            CASE WHEN TG_OP = 'DELETE' THEN OLD.vote_session_id ELSE NEW.vote_session_id END
        ];
        IF TG_OP = 'UPDATE' AND OLD.vote_session_id IS DISTINCT FROM NEW.vote_session_id THEN
            target_ids := array_append(target_ids, OLD.vote_session_id);
        END IF;
    END IF;

    FOREACH target_id IN ARRAY target_ids LOOP
        -- The foreign keys take KEY SHARE locks while inserting subtype rows. NO KEY
        -- UPDATE stays compatible with those locks while serializing the final checks
        -- of two transactions that target the same vote session.
        SELECT kind
        INTO session_kind
        FROM public.vote_sessions
        WHERE id = target_id
        FOR NO KEY UPDATE;

        IF NOT FOUND THEN
            CONTINUE;
        END IF;

        SELECT
            (SELECT count(*) FROM public.build_vote_sessions WHERE vote_session_id = target_id),
            (SELECT count(*) FROM public.generic_vote_sessions WHERE vote_session_id = target_id)
        INTO build_count, generic_count;

        IF NOT (
            (session_kind IN ('build', 'build_edit') AND build_count = 1 AND generic_count = 0
                AND (session_kind = 'build_edit') = EXISTS (
                    SELECT 1 FROM public.build_vote_sessions
                    WHERE vote_session_id = target_id AND proposal_revision IS NOT NULL
                ))
            OR (session_kind = 'generic' AND build_count = 0 AND generic_count = 1)
        ) THEN
            RAISE EXCEPTION USING
                ERRCODE = 'check_violation',
                MESSAGE = format(
                    'vote session %s kind %s has subtype counts build=%s, generic=%s',
                    target_id,
                    session_kind,
                    build_count,
                    generic_count
                ),
                SCHEMA = 'public',
                TABLE = 'vote_sessions',
                CONSTRAINT = 'vote_sessions_kind_subtype_check';
        END IF;
    END LOOP;

    RETURN NULL;
END;
$$;
"""

_PREVIOUS_ENFORCE_SUBTYPE = """
CREATE OR REPLACE FUNCTION public.enforce_vote_session_kind_subtype() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_ids bigint[];
    target_id bigint;
    session_kind text;
    build_count integer;
    delete_log_count integer;
    generic_count integer;
BEGIN
    IF TG_TABLE_NAME = 'vote_sessions' THEN
        target_ids := ARRAY[CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END];
        IF TG_OP = 'UPDATE' AND OLD.id IS DISTINCT FROM NEW.id THEN
            target_ids := array_append(target_ids, OLD.id);
        END IF;
    ELSE
        target_ids := ARRAY[
            CASE WHEN TG_OP = 'DELETE' THEN OLD.vote_session_id ELSE NEW.vote_session_id END
        ];
        IF TG_OP = 'UPDATE' AND OLD.vote_session_id IS DISTINCT FROM NEW.vote_session_id THEN
            target_ids := array_append(target_ids, OLD.vote_session_id);
        END IF;
    END IF;

    FOREACH target_id IN ARRAY target_ids LOOP
        -- The foreign keys take KEY SHARE locks while inserting subtype rows. NO KEY
        -- UPDATE stays compatible with those locks while serializing the final checks
        -- of two transactions that target the same vote session.
        SELECT kind
        INTO session_kind
        FROM public.vote_sessions
        WHERE id = target_id
        FOR NO KEY UPDATE;

        IF NOT FOUND THEN
            CONTINUE;
        END IF;

        SELECT
            (SELECT count(*) FROM public.build_vote_sessions WHERE vote_session_id = target_id),
            (SELECT count(*) FROM public.delete_log_vote_sessions WHERE vote_session_id = target_id),
            (SELECT count(*) FROM public.generic_vote_sessions WHERE vote_session_id = target_id)
        INTO build_count, delete_log_count, generic_count;

        IF NOT (
            (session_kind IN ('build', 'build_edit') AND build_count = 1 AND delete_log_count = 0 AND generic_count = 0
                AND (session_kind = 'build_edit') = EXISTS (
                    SELECT 1 FROM public.build_vote_sessions
                    WHERE vote_session_id = target_id AND proposal_revision IS NOT NULL
                ))
            OR (session_kind = 'delete_log' AND build_count = 0 AND delete_log_count = 1 AND generic_count = 0)
            OR (session_kind = 'generic' AND build_count = 0 AND delete_log_count = 0 AND generic_count = 1)
        ) THEN
            RAISE EXCEPTION USING
                ERRCODE = 'check_violation',
                MESSAGE = format(
                    'vote session %s kind %s has subtype counts build=%s, delete_log=%s, generic=%s',
                    target_id,
                    session_kind,
                    build_count,
                    delete_log_count,
                    generic_count
                ),
                SCHEMA = 'public',
                TABLE = 'vote_sessions',
                CONSTRAINT = 'vote_sessions_kind_subtype_check';
        END IF;
    END LOOP;

    RETURN NULL;
END;
$$;
"""


def _allow_kinds(*kinds: str) -> None:
    values = ", ".join(f"'{kind}'" for kind in kinds)
    for table in _KIND_CHECKS:
        op.drop_constraint(f"{table}_kind_check", table, type_="check")
        op.create_check_constraint(f"{table}_kind_check", table, f"kind IN ({values})")


def _check_settings(*, thresholds: str, closure: str) -> None:
    op.create_check_constraint("runtime_settings_thresholds", "runtime_settings", thresholds)
    op.create_check_constraint("runtime_settings_vote_closure", "runtime_settings", closure)


def _drop_settings_checks() -> None:
    for name in ("runtime_settings_thresholds", "runtime_settings_vote_closure"):
        op.drop_constraint(name, "runtime_settings", type_="check")


def upgrade() -> None:
    # Deleting a session queues the deletion of the posts still recorded for it.
    op.execute(
        "DELETE FROM public.discord_posts p USING public.vote_sessions v WHERE p.resource_kind = 'vote_session' "
        "AND p.resource_key = v.id::text AND v.kind = 'delete_log' AND v.status <> 'open'"
    )
    op.execute("DELETE FROM public.vote_sessions WHERE kind = 'delete_log'")
    # The tables cannot be altered while their deferred checks are pending.
    op.execute(f"SET CONSTRAINTS {_SUBTYPE_CHECKS} IMMEDIATE")
    op.execute(f"SET CONSTRAINTS {_SUBTYPE_CHECKS} DEFERRED")
    op.drop_table("delete_log_vote_sessions")
    op.execute(_ENFORCE_SUBTYPE)

    for table in ("guild_vote_emojis", "guild_vote_role_weights"):
        op.execute(f"DELETE FROM public.{table} WHERE kind = 'delete_log'")
    _allow_kinds("build", "build_edit", "generic")
    op.create_table_comment("vote_sessions", _SESSION_COMMENT, existing_comment=_PREVIOUS_SESSION_COMMENT)

    _drop_settings_checks()
    for column in ("delete_vote_pass_threshold", "delete_vote_fail_threshold", "delete_vote_quorum"):
        op.drop_column("runtime_settings", column)
    _check_settings(
        thresholds="build_vote_pass_threshold > 0 AND build_vote_fail_threshold < 0",
        closure="build_vote_quorum > 0 AND build_vote_staff_days BETWEEN 1 AND 365",
    )

    # Wildcards such as `vote.**` still match other permissions.
    for table in ("permission_grants", "permission_role_patterns"):
        op.execute(f"DELETE FROM public.{table} WHERE pattern LIKE 'vote.log_delete.%'")


def downgrade() -> None:
    _drop_settings_checks()
    for column, default in (("pass_threshold", "3"), ("fail_threshold", "-3")):
        name = f"delete_vote_{column}"
        op.add_column(
            "runtime_settings", sa.Column(name, sa.SmallInteger(), server_default=sa.text(default), nullable=False)
        )
        op.alter_column("runtime_settings", name, server_default=None)
    op.add_column(
        "runtime_settings",
        sa.Column("delete_vote_quorum", sa.SmallInteger(), server_default=sa.text("3"), nullable=False),
    )
    _check_settings(
        thresholds="build_vote_pass_threshold > 0 AND build_vote_fail_threshold < 0 "
        "AND delete_vote_pass_threshold > 0 AND delete_vote_fail_threshold < 0",
        closure="build_vote_quorum > 0 AND delete_vote_quorum > 0 AND build_vote_staff_days BETWEEN 1 AND 365",
    )

    op.create_table_comment("vote_sessions", _PREVIOUS_SESSION_COMMENT, existing_comment=_SESSION_COMMENT)
    _allow_kinds("build", "build_edit", "delete_log", "generic")
    op.create_table(
        "delete_log_vote_sessions",
        sa.Column("vote_session_id", sa.BigInteger(), nullable=False),
        sa.Column("target_message_id", sa.BigInteger(), nullable=False),
        sa.Column("target_channel_id", sa.BigInteger(), nullable=False),
        sa.Column("target_server_id", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("vote_session_id", name="delete_log_vote_sessions_pkey"),
        sa.ForeignKeyConstraint(
            ["vote_session_id"],
            ["vote_sessions.id"],
            name="delete_log_vote_sessions_vote_session_id_fkey",
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        comment="Store the Discord message targeted by a deletion vote.",
    )
    op.execute(_PREVIOUS_ENFORCE_SUBTYPE)
    op.execute(
        "CREATE CONSTRAINT TRIGGER delete_log_vote_sessions_kind_subtype_check "
        "AFTER INSERT OR DELETE OR UPDATE ON public.delete_log_vote_sessions "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.enforce_vote_session_kind_subtype()"
    )
