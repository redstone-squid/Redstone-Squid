"""Store the source message IDs in door expansion facts as text, like new ones."""

from alembic import op

revision = "7e4a9c2d6b18"
down_revision = "d3b7f05c9a1e"
branch_labels = None
depends_on = None
compatible_with_parent = True


def _rewrite(pattern: str, replacement: str) -> None:
    # The doors themselves do not change, so this adds no build history and recomputes nothing.
    op.execute("ALTER TABLE public.doors DISABLE TRIGGER USER")
    # Quotes inside a JSON string are escaped, so the pattern matches only real keys.
    for table, column in (("doors", "parameterization"), ("submission_drafts", "door_parameterization")):
        op.execute(f"""
            UPDATE public.{table}
            SET {column} = regexp_replace({column}::text, '{pattern}', '{replacement}', 'g')::jsonb
            WHERE {column}::text ~ '{pattern}'
        """)
    op.execute("ALTER TABLE public.doors ENABLE TRIGGER USER")


def upgrade() -> None:
    _rewrite('"source_message_id": ([0-9]+)', r'"source_message_id": "\1"')


def downgrade() -> None:
    _rewrite('"source_message_id": "([0-9]+)"', r'"source_message_id": \1')
