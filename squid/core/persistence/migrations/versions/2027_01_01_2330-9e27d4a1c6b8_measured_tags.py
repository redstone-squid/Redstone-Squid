"""Mark tags that a schematic decides."""

from alembic import op

revision = "9e27d4a1c6b8"
down_revision = "4c7be1905d3f"
branch_labels = None
depends_on = None
compatible_with_parent = True


def _allow(*origins: str) -> None:
    op.drop_constraint("build_tag_assignments_origin_check", "build_tag_assignments", type_="check")
    op.create_check_constraint(
        "build_tag_assignments_origin_check",
        "build_tag_assignments",
        f"origin IN ({', '.join(map(repr, origins))})",
    )


def upgrade() -> None:
    _allow("submitted", "inferred", "moderated", "legacy_import", "measured")


def downgrade() -> None:
    op.execute("""
        SELECT public.begin_build_edit(jsonb_build_object(
            'operation', 'edit', 'source', 'measured_tags_downgrade', 'actor_account_id', NULL,
            'actor_system', 'migration', 'correlation_kind', NULL, 'correlation_id', NULL, 'comment', NULL,
            'operation_id', gen_random_uuid()
        ))
    """)
    op.execute("UPDATE build_tag_assignments SET origin = 'submitted' WHERE origin = 'measured'")
    op.execute("SELECT public.close_build_edit()")
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _allow("submitted", "inferred", "moderated", "legacy_import")
