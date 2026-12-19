"""Mark record publications that gain a holder, and index recent ones.

A new release republishes every title with wider ranges and the same holders, so recent holder
changes walked ~160k publications to find five. They now walk only publications that gained one.

The backfill compares each publication with the title's previous one. All-time results compare
exactly. A release result counts when it has a holder the previous publication held at no release,
so a holder moving between releases is missed; the publisher compares release by release.

Revision ID: 5b1d7e3a9c42
Revises: d03e0bbd315a
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5b1d7e3a9c42"
down_revision: str | Sequence[str] | None = "d03e0bbd315a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# The previous release inserts publications without the flag, which then defaults to false.
compatible_with_parent = True

_GAINS = """
SELECT p.id
FROM record_timeline_publications AS p
LEFT JOIN LATERAL (
    SELECT e.id FROM record_timeline_publications AS e
    WHERE e.title_id = p.title_id AND (e.published_at, e.id) < (p.published_at, p.id)
    ORDER BY e.published_at DESC, e.id DESC
    LIMIT 1
) AS q ON true
WHERE EXISTS (
    SELECT FROM record_timeline_published_outcomes AS po
    JOIN record_timeline_outcomes AS o ON o.id = po.outcome_id
    CROSS JOIN LATERAL jsonb_path_query_array(o.payload, '$.holders[*].build_id') AS now(ids)
    WHERE po.publication_id = p.id
      AND jsonb_array_length(now.ids) > 0
      AND NOT coalesce((
          SELECT jsonb_agg(holder)
          FROM record_timeline_published_outcomes AS qo
          JOIN record_timeline_outcomes AS b ON b.id = qo.outcome_id
          CROSS JOIN LATERAL jsonb_array_elements(
              jsonb_path_query_array(b.payload, '$.holders[*].build_id')
          ) AS holder
          WHERE qo.publication_id = q.id AND (qo.releases IS NULL) = (po.releases IS NULL)
      ), '[]'::jsonb) @> now.ids
)
"""


def upgrade() -> None:
    op.add_column(
        "record_timeline_publications",
        sa.Column("gains_holder", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    # The ledger rejects updates; this fills a new column without changing what was published.
    op.execute("ALTER TABLE record_timeline_publications DISABLE TRIGGER record_timeline_publications_immutable")
    op.execute(f"UPDATE record_timeline_publications SET gains_holder = true WHERE id IN ({_GAINS})")
    op.execute("ALTER TABLE record_timeline_publications ENABLE TRIGGER record_timeline_publications_immutable")
    op.drop_index("record_timeline_publications_time_idx", table_name="record_timeline_publications")
    op.create_index(
        "record_timeline_publications_gains_idx",
        "record_timeline_publications",
        ["published_at"],
        postgresql_where=sa.text("gains_holder"),
    )


def downgrade() -> None:
    op.drop_index("record_timeline_publications_gains_idx", table_name="record_timeline_publications")
    op.create_index("record_timeline_publications_time_idx", "record_timeline_publications", ["published_at"])
    op.drop_column("record_timeline_publications", "gains_holder")
