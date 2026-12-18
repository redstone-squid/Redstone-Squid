"""Store conversations between staff and submitters, starting from the feedback on rejections."""

import sqlalchemy as sa
from alembic import op
from alembic_utils.pg_function import PGFunction
from sqlalchemy.dialects import postgresql

revision = "09a0247764f7"
down_revision = "4b9e2c7a1d53"
branch_labels = None
depends_on = None
# The previous release ignores the new tables and still writes build_submissions.feedback,
# which stays until the next migration.
compatible_with_parent = True

# A build sent back for changes is decided, or deleted, like a pending one.
_DECISION_FUNCTION = "returns trigger\n    LANGUAGE plpgsql\n    AS $$\nDECLARE\n    target_revision bigint;\n    decided_status integer;\nBEGIN\n    IF TG_TABLE_NAME = 'vote_sessions' THEN\n        IF NEW.result IN ('denied', 'cancelled') THEN\n            UPDATE public.build_submissions SET decision = CASE NEW.result WHEN 'denied' THEN 'rejected' ELSE 'cancelled' END\n            WHERE edit_vote_id = NEW.id AND decision = 'pending';\n        END IF;\n    ELSE\n        SELECT build_revision, (snapshot #>> '{build,submission_status}')::integer\n        INTO target_revision, decided_status FROM public.build_history_states WHERE id = NEW.after_state_id;\n        IF NEW.operation = 'create' THEN\n            INSERT INTO public.build_submissions (build_id, submitter_account_id, content)\n            SELECT b.id, b.submitter_account_id, jsonb_build_object('spec', jsonb_build_object(\n                'category', b.category, 'display_name', b.display_name, 'description', b.description,\n                'compatibility', b.release_declaration, 'version_spec', b.version_spec, 'dimensions', jsonb_build_array(b.width, b.height, b.depth)))\n            FROM public.builds b WHERE b.id = NEW.build_id AND b.submitter_account_id IS NOT NULL\n            ON CONFLICT (build_id) WHERE edit_vote_id IS NULL DO NOTHING;\n        END IF;\n        IF NEW.source = 'build_edit_vote' AND NEW.correlation_kind = 'vote_session' THEN\n            UPDATE public.build_submissions SET decision = 'approved', decided_revision = target_revision\n            WHERE edit_vote_id = NEW.correlation_id::bigint AND decision = 'pending';\n        END IF;\n        IF NEW.before_state_id IS NOT NULL THEN\n            UPDATE public.build_submissions SET decision = 'stale'\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NOT NULL AND decision = 'pending'\n                AND base_revision IS DISTINCT FROM target_revision;\n            UPDATE public.vote_sessions v SET status = 'closed', result = 'cancelled'\n            FROM public.build_vote_sessions t\n            WHERE v.id = t.vote_session_id AND t.build_id = NEW.build_id AND v.status = 'open'\n                AND coalesce(t.proposal_revision, t.reviewed_revision) IS DISTINCT FROM target_revision;\n        END IF;\n        IF NEW.operation = 'delete' THEN\n            UPDATE public.build_submissions SET decision = 'cancelled'\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision IN ('pending', 'changes_requested');\n        ELSIF decided_status = 0 AND NEW.before_state_id IS NOT NULL THEN\n            UPDATE public.build_submissions SET decision = 'pending', decided_revision = NULL\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL;\n            PERFORM public.publish_domain_event('build.review_requested', 1::smallint, 'build', NEW.build_id, jsonb_build_object('revision', target_revision));\n        ELSIF decided_status IN (1, 2) THEN\n            UPDATE public.build_submissions SET decision = CASE decided_status WHEN 1 THEN 'approved' ELSE 'rejected' END,\n                decided_revision = target_revision\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision IN ('pending', 'changes_requested');\n        END IF;\n    END IF;\n    RETURN NULL;\nEND;\n$$"
_OLD_DECISION_FUNCTION = "returns trigger\n LANGUAGE plpgsql\nAS $function$\nDECLARE\n    target_revision bigint;\n    decided_status integer;\nBEGIN\n    IF TG_TABLE_NAME = 'vote_sessions' THEN\n        IF NEW.result IN ('denied', 'cancelled') THEN\n            UPDATE public.build_submissions SET decision = CASE NEW.result WHEN 'denied' THEN 'rejected' ELSE 'cancelled' END\n            WHERE edit_vote_id = NEW.id AND decision = 'pending';\n        END IF;\n    ELSE\n        SELECT build_revision, (snapshot #>> '{build,submission_status}')::integer\n        INTO target_revision, decided_status FROM public.build_history_states WHERE id = NEW.after_state_id;\n        IF NEW.operation = 'create' THEN\n            INSERT INTO public.build_submissions (build_id, submitter_account_id, content)\n            SELECT b.id, b.submitter_account_id, jsonb_build_object('spec', jsonb_build_object(\n                'category', b.category, 'display_name', b.display_name, 'description', b.description,\n                'compatibility', b.release_declaration, 'version_spec', b.version_spec, 'dimensions', jsonb_build_array(b.width, b.height, b.depth)))\n            FROM public.builds b WHERE b.id = NEW.build_id AND b.submitter_account_id IS NOT NULL\n            ON CONFLICT (build_id) WHERE edit_vote_id IS NULL DO NOTHING;\n        END IF;\n        IF NEW.source = 'build_edit_vote' AND NEW.correlation_kind = 'vote_session' THEN\n            UPDATE public.build_submissions SET decision = 'approved', decided_revision = target_revision\n            WHERE edit_vote_id = NEW.correlation_id::bigint AND decision = 'pending';\n        END IF;\n        IF NEW.before_state_id IS NOT NULL THEN\n            UPDATE public.build_submissions SET decision = 'stale'\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NOT NULL AND decision = 'pending'\n                AND base_revision IS DISTINCT FROM target_revision;\n            UPDATE public.vote_sessions v SET status = 'closed', result = 'cancelled'\n            FROM public.build_vote_sessions t\n            WHERE v.id = t.vote_session_id AND t.build_id = NEW.build_id AND v.status = 'open'\n                AND coalesce(t.proposal_revision, t.reviewed_revision) IS DISTINCT FROM target_revision;\n        END IF;\n        IF NEW.operation = 'delete' THEN\n            UPDATE public.build_submissions SET decision = 'cancelled'\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision = 'pending';\n        ELSIF decided_status = 0 AND NEW.before_state_id IS NOT NULL THEN\n            UPDATE public.build_submissions SET decision = 'pending', decided_revision = NULL\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL;\n            PERFORM public.publish_domain_event('build.review_requested', 1::smallint, 'build', NEW.build_id, jsonb_build_object('revision', target_revision));\n        ELSIF decided_status IN (1, 2) THEN\n            UPDATE public.build_submissions SET decision = CASE decided_status WHEN 1 THEN 'approved' ELSE 'rejected' END,\n                decided_revision = target_revision\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision = 'pending';\n        END IF;\n    END IF;\n    RETURN NULL;\nEND;\n$function$"


def _decision_function(definition: str) -> PGFunction:
    return PGFunction(schema="public", signature="record_submission_decision()", definition=definition)


def upgrade() -> None:
    op.replace_entity(_decision_function(_DECISION_FUNCTION))
    op.create_table(
        "conversations",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("subject_kind", sa.Text(), nullable=False),
        sa.Column("subject_key", sa.Text(), nullable=False),
        sa.Column("awaiting", sa.Text(), nullable=True),
        sa.Column(
            "decision",
            sa.Text(),
            nullable=True,
            comment="The staff decision in force; None while staff have not decided.",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("awaiting IN ('staff', 'author')", name="conversations_awaiting_check"),
        sa.CheckConstraint(
            "decision IN ('approved', 'rejected', 'changes_requested')", name="conversations_decision_check"
        ),
        sa.CheckConstraint("subject_kind IN ('build', 'build_edit')", name="conversations_subject_kind_check"),
        sa.PrimaryKeyConstraint("id", name=op.f("conversations_pkey")),
        sa.UniqueConstraint("subject_kind", "subject_key", name="conversations_subject_key"),
        comment="One review subject's timeline, with who it waits on.",
    )
    op.create_index(
        "conversations_awaiting_idx",
        "conversations",
        ["awaiting", "updated_at"],
        unique=False,
        postgresql_where=sa.text("awaiting IS NOT NULL"),
    )
    op.create_table(
        "conversation_entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("conversation_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("event", sa.Text(), nullable=True),
        sa.Column("author_account_id", sa.Integer(), nullable=True, comment="None when Squid wrote the entry itself."),
        sa.Column("from_staff", sa.Boolean(), nullable=False),
        sa.Column(
            "signed_as_staff",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment='Shown to participants as "Staff" rather than by name.',
        ),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column(
            "reasons", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("revision", sa.BigInteger(), nullable=True, comment="The build revision an event concerns."),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "(kind = 'event') = (event IS NOT NULL) AND (kind = 'event' OR body IS NOT NULL)",
            name="conversation_entries_event_check",
        ),
        sa.CheckConstraint(
            "event IN ('approved', 'rejected', 'changes_requested', 'resubmitted', 'reopened')",
            name="conversation_entries_event_kind_check",
        ),
        sa.CheckConstraint("kind IN ('message', 'note', 'event')", name="conversation_entries_kind_check"),
        sa.CheckConstraint("NOT signed_as_staff OR from_staff", name="conversation_entries_signature_check"),
        sa.CheckConstraint("char_length(body) <= 2000", name="conversation_entries_body_check"),
        sa.ForeignKeyConstraint(
            ["author_account_id"],
            ["accounts.id"],
            name=op.f("conversation_entries_author_account_id_fkey"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("conversation_entries_conversation_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("conversation_entries_pkey")),
        comment="A message, staff note or review event, never changed once written.",
    )
    op.create_index("conversation_entries_author_idx", "conversation_entries", ["author_account_id"], unique=False)
    op.create_index(
        "conversation_entries_conversation_idx", "conversation_entries", ["conversation_id", "id"], unique=False
    )
    # Only rejections showed feedback. A new build's reviewer is the actor who moved it to its
    # decided revision; a staff decision on an edit left no history, so it stays unattributed.
    op.execute("""
        CREATE TEMPORARY TABLE rejected_feedback ON COMMIT DROP AS
        SELECT CASE WHEN s.edit_vote_id IS NULL THEN 'build' ELSE 'build_edit' END AS subject_kind,
               CASE WHEN s.edit_vote_id IS NULL THEN s.build_id::text ELSE s.id::text END AS subject_key,
               left(s.feedback, 2000) AS body, s.decided_revision AS revision, s.submitted_at,
               (SELECT h.actor_account_id FROM public.build_edit_history h
                JOIN public.build_history_states a ON a.id = h.after_state_id
                JOIN public.accounts account ON account.id = h.actor_account_id
                WHERE s.edit_vote_id IS NULL AND h.build_id = s.build_id AND a.build_revision = s.decided_revision
                ORDER BY h.id DESC LIMIT 1) AS author_account_id
        FROM public.build_submissions s
        WHERE s.feedback IS NOT NULL AND s.decision = 'rejected';

        INSERT INTO public.conversations (subject_kind, subject_key, decision)
        SELECT DISTINCT subject_kind, subject_key, 'rejected' FROM rejected_feedback;

        INSERT INTO public.conversation_entries
            (conversation_id, kind, event, author_account_id, from_staff, body, revision, created_at)
        SELECT c.id, 'event', 'rejected', f.author_account_id, true, f.body, f.revision, f.submitted_at
        FROM rejected_feedback f
        JOIN public.conversations c ON c.subject_kind = f.subject_kind AND c.subject_key = f.subject_key;
    """)


def downgrade() -> None:
    op.replace_entity(_decision_function(_OLD_DECISION_FUNCTION))
    op.drop_index("conversation_entries_conversation_idx", table_name="conversation_entries")
    op.drop_index("conversation_entries_author_idx", table_name="conversation_entries")
    op.drop_table("conversation_entries")
    op.drop_index(
        "conversations_awaiting_idx", table_name="conversations", postgresql_where=sa.text("awaiting IS NOT NULL")
    )
    op.drop_table("conversations")
