"""Queue a separate Discord post with the result when a poll closes.

Revision ID: a93d5e2f7c06
Revises: e07a4c91d3b8
Create Date: 2026-12-29 18:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a93d5e2f7c06"
down_revision: str | Sequence[str] | None = "e07a4c91d3b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
# The previous bot cannot read queued poll results.
compatible_with_parent = False

_KINDS = ("build", "vote_session", "starboard_entry", "inference_run", "submission_draft")
_SURFACES = ("build_card", "build_review", "vote_card", "starboard_entry", "submission_status")

_ENQUEUE = """
CREATE OR REPLACE FUNCTION public.enqueue_vote_session_sync() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_key bigint;
BEGIN
    IF TG_TABLE_NAME = 'vote_sessions' THEN
        target_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
        PERFORM public.upsert_discord_sync_request(
            'vote_session', target_key::text, CASE WHEN TG_OP = 'DELETE' THEN 'delete' ELSE 'refresh' END
        );
        IF TG_OP = 'DELETE' AND OLD.kind = 'generic' THEN
            PERFORM public.upsert_discord_sync_request('poll_result', target_key::text, 'delete');
        ELSIF TG_OP = 'UPDATE' AND NEW.kind = 'generic' AND NEW.status = 'closed' AND OLD.status <> 'closed' THEN
            PERFORM public.upsert_discord_sync_request('poll_result', target_key::text, 'refresh');
        END IF;
    ELSE
        -- When the vote is going away with its session, the session's own trigger queues the deletion.
        target_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.vote_session_id ELSE NEW.vote_session_id END;
        IF EXISTS (SELECT 1 FROM public.vote_sessions WHERE id = target_key) THEN
            PERFORM public.upsert_discord_sync_request('vote_session', target_key::text, 'refresh');
        END IF;
    END IF;
    RETURN NULL;
END;
$$;
"""

_PREVIOUS_ENQUEUE = """
CREATE OR REPLACE FUNCTION public.enqueue_vote_session_sync() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    target_key bigint;
BEGIN
    IF TG_TABLE_NAME = 'vote_sessions' THEN
        target_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END;
        PERFORM public.upsert_discord_sync_request(
            'vote_session', target_key::text, CASE WHEN TG_OP = 'DELETE' THEN 'delete' ELSE 'refresh' END
        );
    ELSE
        -- When the vote is going away with its session, the session's own trigger queues the deletion.
        target_key := CASE WHEN TG_OP = 'DELETE' THEN OLD.vote_session_id ELSE NEW.vote_session_id END;
        IF EXISTS (SELECT 1 FROM public.vote_sessions WHERE id = target_key) THEN
            PERFORM public.upsert_discord_sync_request('vote_session', target_key::text, 'refresh');
        END IF;
    END IF;
    RETURN NULL;
END;
$$;
"""


def _allow(table: str, column: str, values: Sequence[str]) -> None:
    name = f"{table}_{column}_check"
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, f"{column} IN ({', '.join(f"'{value}'" for value in values)})")


def upgrade() -> None:
    _allow("discord_posts", "resource_kind", (*_KINDS, "poll_result"))
    _allow("discord_posts", "surface", (*_SURFACES, "poll_result"))
    _allow("discord_sync_queue", "resource_kind", (*_KINDS, "poll_result"))
    op.execute(_ENQUEUE)


def downgrade() -> None:
    op.execute(_PREVIOUS_ENQUEUE)
    for table in ("discord_sync_queue", "discord_post_sends", "discord_posts"):
        op.execute(f"DELETE FROM public.{table} WHERE resource_kind = 'poll_result'")
    _allow("discord_sync_queue", "resource_kind", _KINDS)
    _allow("discord_posts", "surface", _SURFACES)
    _allow("discord_posts", "resource_kind", _KINDS)
