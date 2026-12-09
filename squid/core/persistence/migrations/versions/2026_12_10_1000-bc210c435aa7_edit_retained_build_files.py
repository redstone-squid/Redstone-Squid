"""Let a reviewed edit replace a build's retained media selection."""

from alembic import op
from sqlalchemy import text

revision = "bc210c435aa7"
down_revision = "5837ac213fa0"
branch_labels = None
depends_on = None

_RECEIPTS = """
SELECT r.upload_id FROM submission_finalization_results f
JOIN submission_receipt_media r USING (job_id)
JOIN media_uploads u ON u.id = r.upload_id
WHERE f.build_id = b.id AND u.draft_id = b.source_submission_draft_id
"""
_VIEW = """
CREATE OR REPLACE VIEW build_retained_media AS
SELECT DISTINCT b.id AS build_id, b.submission_status, a.id AS artifact_id, a.upload_id,
    a.content_type, a.width, a.height, p.medium_content IS NOT NULL AS preview_ready
FROM builds b JOIN LATERAL ({selection}) chosen ON true
JOIN media_artifacts a ON a.upload_id = chosen.upload_id
JOIN media_artifact_objects o ON o.object_key = a.object_key
LEFT JOIN retained_media_previews p ON p.artifact_id = a.id
WHERE a.role = 'output' AND o.deleted_at IS NULL
"""
_BEFORE = "'extra_info', b.extra_info"
_AFTER = _BEFORE + ", 'retained_media_ids', b.retained_media_ids"


def _snapshot(before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure)")
    )
    assert definition is not None and before in definition
    op.execute(definition.replace(before, after))


def upgrade() -> None:
    op.execute("ALTER TABLE builds ADD COLUMN retained_media_ids uuid[]")
    _snapshot(_BEFORE, _AFTER)
    op.execute(
        _VIEW.format(
            selection=_RECEIPTS
            + " AND b.retained_media_ids IS NULL UNION ALL SELECT unnest(b.retained_media_ids) AS upload_id"
        )
    )


def downgrade() -> None:
    op.execute(_VIEW.format(selection=_RECEIPTS))
    _snapshot(_AFTER, _BEFORE)
    op.execute("ALTER TABLE builds DROP COLUMN retained_media_ids")
