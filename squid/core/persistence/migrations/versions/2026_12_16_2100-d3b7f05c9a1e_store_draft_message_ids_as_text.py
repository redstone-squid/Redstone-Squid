"""Store the message IDs in draft credits as text, which browsers do not round."""

from alembic import op

revision = "d3b7f05c9a1e"
down_revision = "8c41d7be02f6"
branch_labels = None
depends_on = None


def _rewrite(old_type: str, new_value: str) -> None:
    for column, path in (("answers", "{credits}"), ("edit_source", "{answers,credits}")):
        op.execute(f"""
            UPDATE public.submission_drafts
            SET {column} = jsonb_set({column}, '{path}', (
                SELECT jsonb_agg(
                    CASE WHEN jsonb_typeof(credit -> 'source_message_id') = '{old_type}'
                        THEN jsonb_set(credit, '{{source_message_id}}', {new_value})
                        ELSE credit
                    END ORDER BY position
                )
                FROM jsonb_array_elements({column} #> '{path}') WITH ORDINALITY AS item(credit, position)
            ))
            WHERE jsonb_path_exists(
                {column}, 'lax $.{path.strip("{}").replace(",", ".")}[*].source_message_id ? (@.type() == "{old_type}")',
                silent => true
            )
        """)


def upgrade() -> None:
    _rewrite("number", "to_jsonb(credit ->> 'source_message_id')")


def downgrade() -> None:
    _rewrite("string", "to_jsonb((credit ->> 'source_message_id')::bigint)")
