"""Name the tag each review decision was about.

Approving a proposal and then tagging its builds are separate transactions. The tag lets the
second add its builds to the decision the first recorded.
"""

import sqlalchemy as sa
from alembic import op

revision = "8c2f6a0d9e15"
down_revision = "3b8e5d1f7c42"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.add_column(
        "tag_review_actions",
        sa.Column(
            "tag_id",
            sa.BigInteger,
            sa.ForeignKey("tag_definitions.id", name="tag_review_actions_tag_id_fkey", ondelete="SET NULL"),
            comment="The proposal or tag decided on, or None for a name no one had proposed.",
        ),
    )
    op.create_table_comment(
        "tag_review_actions", "One staff decision about a tag or an unmatched tag name, and the builds it changed."
    )
    op.create_index("tag_review_actions_tag_id_idx", "tag_review_actions", ["tag_id"])


def downgrade() -> None:
    op.drop_table_comment("tag_review_actions")
    op.drop_column("tag_review_actions", "tag_id")
