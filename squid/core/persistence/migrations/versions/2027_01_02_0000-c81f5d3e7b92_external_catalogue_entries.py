"""Record a build's ID in other sites' catalogues."""

import sqlalchemy as sa
from alembic import op

revision = "c81f5d3e7b92"
down_revision = "9e27d4a1c6b8"
branch_labels = None
depends_on = None
compatible_with_parent = True

_TRIGGERS = (
    "CREATE TRIGGER build_catalogue_entries_capture_edit BEFORE INSERT OR UPDATE OR DELETE "
    "ON public.build_catalogue_entries FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger()",
    "CREATE TRIGGER build_catalogue_entries_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE "
    "ON public.build_catalogue_entries FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change()",
    "CREATE TRIGGER build_catalogue_entries_reject_truncate BEFORE TRUNCATE ON public.build_catalogue_entries "
    "FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger()",
)

# Text in each function before and after this migration.
_CHANGES = (
    (
        "enqueue_build_change()",
        "    -- A link change queues only the Discord sync.\n    IF TG_TABLE_NAME <> 'build_links' THEN\n",
        "    -- A change to a link elsewhere queues only the Discord sync.\n"
        "    IF TG_TABLE_NAME NOT IN ('build_links', 'build_catalogue_entries') THEN\n",
    ),
    (
        "build_history_snapshot_v1(bigint)",
        "FROM public.flying_machines f WHERE f.build_id = b.id)\n",
        "FROM public.flying_machines f WHERE f.build_id = b.id),\n"
        "    'catalogue_entries', (SELECT jsonb_agg(jsonb_build_object('catalogue', r.catalogue, "
        "'entry_id', r.entry_id) ORDER BY r.catalogue) FROM public.build_catalogue_entries r "
        "WHERE r.build_id = b.id)\n",
    ),
)


def upgrade() -> None:
    op.create_table(
        "build_catalogue_entries",
        sa.Column("build_id", sa.BigInteger(), nullable=False),
        sa.Column("catalogue", sa.Text(), nullable=False, comment="An `ExternalCatalogue` value."),
        sa.Column(
            "entry_id",
            sa.Text(),
            nullable=False,
            comment="The ID there, without any prefix the site shows, such as `2005` for FM-2005.",
        ),
        sa.CheckConstraint("catalogue IN ('fmdb')", name="build_catalogue_entries_catalogue_check"),
        sa.CheckConstraint("entry_id <> ''", name="build_catalogue_entries_entry_id_check"),
        sa.ForeignKeyConstraint(
            ["build_id"], ["builds.id"], name="build_catalogue_entries_build_id_fkey", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("build_id", "catalogue", name="build_catalogue_entries_pkey"),
        sa.UniqueConstraint("catalogue", "entry_id", name="build_catalogue_entries_entry_key"),
        comment="The same build in another site's catalogue.",
    )
    for signature, old, new in _CHANGES:
        _edit_function(signature, old, new)
    for trigger in _TRIGGERS:
        op.execute(trigger)


def downgrade() -> None:
    for signature, old, new in _CHANGES:
        _edit_function(signature, new, old)
    op.drop_table("build_catalogue_entries")


def _edit_function(signature: str, old: str, new: str) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        sa.text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": f"public.{signature}"}
    )
    if definition.count(old) != 1:
        msg = f"public.{signature} is not the version that this migration changes."
        raise RuntimeError(msg)
    connection.exec_driver_sql(definition.replace(old, new).replace("%", "%%"))
