"""Keep a schematic file's redstone components and the oldest release that has them all."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "8a4f2d9be613"
down_revision = "1d9c6e0f7ab4"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    # The worker fills these in as it analyzes each file again.
    op.add_column(
        "schematic_files",
        sa.Column(
            "layout",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="Positions of the redstone components by kind and settings. See `ComponentLayout`.\n\n"
            "Null until the file is analyzed again. Large builds take megabytes, so select it only when needed.",
        ),
    )
    op.add_column(
        "schematic_files",
        sa.Column(
            "oldest_release",
            sa.Text(),
            nullable=True,
            comment="The first Java release with every component in the file, such as `1.11.0`. See `OldestRelease`.\n\n"
            "The build may need a newer one. Null until the file is analyzed again, or if its components are all older\n"
            "than the version catalogue.",
        ),
    )
    op.add_column(
        "schematic_files",
        sa.Column(
            "oldest_release_component",
            sa.Text(),
            nullable=True,
            comment="A component added in `oldest_release`, such as `observer`.",
        ),
    )
    op.add_column(
        "schematic_files",
        sa.Column(
            "failed_analysis",
            sa.Text(),
            nullable=True,
            comment="The analyzer and schema version, such as `nucleation-0.22.0/6`, that failed to analyze the stored "
            "file again.\n\nThe worker tries again once either is newer or someone changes the launches.",
        ),
    )
    op.create_check_constraint(
        "schematic_files_oldest_release_complete",
        "schematic_files",
        "(oldest_release IS NULL) = (oldest_release_component IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("schematic_files_oldest_release_complete", "schematic_files", type_="check")
    op.drop_column("schematic_files", "failed_analysis")
    op.drop_column("schematic_files", "oldest_release_component")
    op.drop_column("schematic_files", "oldest_release")
    op.drop_column("schematic_files", "layout")
