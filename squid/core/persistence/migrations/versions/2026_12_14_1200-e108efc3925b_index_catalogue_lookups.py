"""Index the first category of a series and the latest wording of a title."""

from alembic import op

revision = "e108efc3925b"
down_revision = "3c9e1f7a5b24"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.create_index(
        "record_categories_series_idx",
        "record_categories",
        [
            "build_kind",
            "edition",
            "orientation",
            "type_ids",
            "type_names",
            "restriction_ids",
            "restriction_values",
            "id",
        ],
    )
    op.create_index("title_definitions_latest_idx", "title_definitions", ["title_id", "id"])
    op.drop_index("title_definitions_title_idx", table_name="title_definitions")


def downgrade() -> None:
    op.create_index("title_definitions_title_idx", "title_definitions", ["title_id"])
    op.drop_index("title_definitions_latest_idx", table_name="title_definitions")
    op.drop_index("record_categories_series_idx", table_name="record_categories")
