"""Move unresolved tag names out of builds.extra_info.

Revision ID: e27d5b90c4f8
Revises: c41f7a9be260
Create Date: 2026-12-28 15:00:00
"""

from collections.abc import Iterator, Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "e27d5b90c4f8"
down_revision: str | Sequence[str] | None = "c41f7a9be260"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False

_KEYS = "ARRAY['unknown_restrictions', 'unknown_patterns', 'unknown_showcase_tags']"
# Resolution drops these defaults, so builds never keep them as unresolved restrictions.
_IMPLICIT = {"locational", "directional", "loc", "dir"}

_SNAPSHOT = r"""
CREATE OR REPLACE FUNCTION public.build_history_snapshot_v1(target_build_id bigint) RETURNS jsonb
    LANGUAGE sql STABLE
    SET timezone = 'UTC'
    AS $$
SELECT jsonb_build_object(
    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info || jsonb_strip_nulls(jsonb_build_object(
        -- Snapshots keep the shape these names had when builds stored them in extra_info.
        'unknown_restrictions', (SELECT jsonb_object_agg(f.restriction_field, f.names) FROM (SELECT u.restriction_field, jsonb_agg(u.name ORDER BY u.position) AS names FROM public.build_unresolved_tags u WHERE u.build_id = b.id AND u.kind = 'restriction' GROUP BY u.restriction_field) f),
        'unknown_patterns', (SELECT jsonb_agg(u.name ORDER BY u.position) FROM public.build_unresolved_tags u WHERE u.build_id = b.id AND u.kind = 'pattern'),
        'unknown_showcase_tags', (SELECT jsonb_agg(u.name ORDER BY u.position) FROM public.build_unresolved_tags u WHERE u.build_id = b.id AND u.kind = 'showcase')
    )), 'retained_media_ids', b.retained_media_ids, 'width', b.width, 'height', b.height, 'depth', b.depth, 'reported_volume', b.reported_volume, 'reported_volume_approximate', b.reported_volume_approximate, 'dimensions_approximate', b.dimensions_approximate, 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', b.category, 'ai_generated', b.ai_generated, 'record_eligible', b.record_eligible, 'release_declaration', b.release_declaration, 'version_spec', b.version_spec, 'timing_convention', b.timing_convention, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url, 'predecessor_id', b.predecessor_id, 'iteration_note', b.iteration_note),
    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', d.door_width, 'door_height', d.door_height, 'door_depth', d.door_depth, 'expansion', d.parameterization, 'normal_opening_time', d.opening_time, 'normal_closing_time', d.closing_time, 'visible_opening_time', d.opening_visible_time, 'visible_closing_time', d.closing_visible_time, 'opening_reset_time', d.opening_reset_time, 'closing_reset_time', d.closing_reset_time, 'normal_opening_time_approximate', d.opening_time_approximate, 'normal_closing_time_approximate', d.closing_time_approximate, 'visible_opening_time_approximate', d.opening_visible_time_approximate, 'visible_closing_time_approximate', d.closing_visible_time_approximate, 'opening_reset_time_approximate', d.opening_reset_time_approximate, 'closing_reset_time_approximate', d.closing_reset_time_approximate) FROM (SELECT e.*, door.orientation, door.parameterization FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),
    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time, 'extension_reset_time', d.extension_reset_time, 'retraction_reset_time', d.retraction_reset_time, 'extension_time_approximate', d.extension_time_approximate, 'retraction_time_approximate', d.retraction_time_approximate, 'extension_reset_time_approximate', d.extension_reset_time_approximate, 'retraction_reset_time_approximate', d.retraction_reset_time_approximate) FROM public.extenders d WHERE d.build_id = b.id),
    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'account_id', c.account_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),
    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'account_id', c.account_id, 'account_source', c.account_source, 'proposed_account_id', c.proposed_account_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'display_role', c.display_role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),
    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'label', v.label, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),
    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'definition_revision', r.definition_revision, 'inherited_from', r.inherited_from, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),
    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),
    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),
    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)
) || jsonb_strip_nulls(jsonb_build_object(
    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance')
)) FROM public.builds b WHERE b.id = target_build_id;
$$;
"""

_PREVIOUS_SNAPSHOT = r"""
CREATE OR REPLACE FUNCTION public.build_history_snapshot_v1(target_build_id bigint) RETURNS jsonb
    LANGUAGE sql STABLE
    SET timezone = 'UTC'
    AS $$
SELECT jsonb_build_object(
    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info, 'retained_media_ids', b.retained_media_ids, 'width', b.width, 'height', b.height, 'depth', b.depth, 'reported_volume', b.reported_volume, 'reported_volume_approximate', b.reported_volume_approximate, 'dimensions_approximate', b.dimensions_approximate, 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', b.category, 'ai_generated', b.ai_generated, 'record_eligible', b.record_eligible, 'release_declaration', b.release_declaration, 'version_spec', b.version_spec, 'timing_convention', b.timing_convention, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url, 'predecessor_id', b.predecessor_id, 'iteration_note', b.iteration_note),
    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', d.door_width, 'door_height', d.door_height, 'door_depth', d.door_depth, 'expansion', d.parameterization, 'normal_opening_time', d.opening_time, 'normal_closing_time', d.closing_time, 'visible_opening_time', d.opening_visible_time, 'visible_closing_time', d.closing_visible_time, 'opening_reset_time', d.opening_reset_time, 'closing_reset_time', d.closing_reset_time, 'normal_opening_time_approximate', d.opening_time_approximate, 'normal_closing_time_approximate', d.closing_time_approximate, 'visible_opening_time_approximate', d.opening_visible_time_approximate, 'visible_closing_time_approximate', d.closing_visible_time_approximate, 'opening_reset_time_approximate', d.opening_reset_time_approximate, 'closing_reset_time_approximate', d.closing_reset_time_approximate) FROM (SELECT e.*, door.orientation, door.parameterization FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),
    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time, 'extension_reset_time', d.extension_reset_time, 'retraction_reset_time', d.retraction_reset_time, 'extension_time_approximate', d.extension_time_approximate, 'retraction_time_approximate', d.retraction_time_approximate, 'extension_reset_time_approximate', d.extension_reset_time_approximate, 'retraction_reset_time_approximate', d.retraction_reset_time_approximate) FROM public.extenders d WHERE d.build_id = b.id),
    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'account_id', c.account_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),
    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'account_id', c.account_id, 'account_source', c.account_source, 'proposed_account_id', c.proposed_account_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'display_role', c.display_role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),
    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'label', v.label, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),
    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'definition_revision', r.definition_revision, 'inherited_from', r.inherited_from, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),
    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),
    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),
    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)
) || jsonb_strip_nulls(jsonb_build_object(
    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance')
)) FROM public.builds b WHERE b.id = target_build_id;
$$;
"""


def _rows(build_id: int, info: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield the rows for one build, keeping the first spelling of each name as saving did."""
    entries = [
        ("restriction", field, name) for field, names in info.get("unknown_restrictions", {}).items() for name in names
    ]
    entries += [("pattern", None, name) for name in info.get("unknown_patterns", [])]
    entries += [("showcase", None, name) for name in info.get("unknown_showcase_tags", [])]
    seen = {("restriction", name) for name in _IMPLICIT}
    for position, (kind, field, name) in enumerate(entries):
        normalized = " ".join(name.casefold().split())
        if normalized and (kind, normalized) not in seen:
            seen.add((kind, normalized))
            yield {
                "build_id": build_id,
                "kind": kind,
                "normalized_name": normalized,
                "name": name.strip(),
                "restriction_field": field,
                "position": position,
            }


def upgrade() -> None:
    table = op.create_table(
        "build_unresolved_tags",
        sa.Column("build_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "normalized_name",
            sa.Text(),
            nullable=False,
            comment="The name as `normalize_tag_name` returns it; a build holds each one once per kind.",
        ),
        sa.Column("name", sa.Text(), nullable=False, comment="The name as it was typed."),
        sa.Column("restriction_field", sa.Text(), nullable=True),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("kind IN ('restriction', 'pattern', 'showcase')", name="build_unresolved_tags_kind_check"),
        sa.CheckConstraint(
            "(kind = 'restriction') = (restriction_field IS NOT NULL)", name="build_unresolved_tags_field_check"
        ),
        sa.CheckConstraint("btrim(name) <> ''", name="build_unresolved_tags_name_check"),
        sa.ForeignKeyConstraint(
            ["build_id"], ["builds.id"], name="build_unresolved_tags_build_id_fkey", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("build_id", "kind", "normalized_name"),
        comment="A tag name on a build that matches no approved tag.",
    )
    stored = op.get_bind().execute(
        sa.text(f"SELECT id, extra_info FROM builds WHERE extra_info ?| {_KEYS} ORDER BY id")
    )
    op.bulk_insert(table, [row for build_id, info in stored for row in _rows(build_id, info)])
    op.create_index("build_unresolved_tags_name_idx", "build_unresolved_tags", ["kind", "normalized_name"])
    # The names only move, so this must not record edits or queue work for these builds.
    op.execute("ALTER TABLE builds DISABLE TRIGGER USER")
    op.execute(f"UPDATE builds SET extra_info = extra_info - {_KEYS} WHERE extra_info ?| {_KEYS}")
    op.execute("ALTER TABLE builds ENABLE TRIGGER USER")
    op.execute(_SNAPSHOT)
    op.execute("""
        CREATE TRIGGER build_unresolved_tags_capture_edit
            BEFORE INSERT OR UPDATE OR DELETE ON public.build_unresolved_tags
            FOR EACH ROW
            EXECUTE FUNCTION public.capture_build_edit_trigger()
    """)
    op.execute("""
        CREATE TRIGGER build_unresolved_tags_enqueue_build_change
            AFTER INSERT OR DELETE OR UPDATE ON public.build_unresolved_tags
            FOR EACH ROW
            EXECUTE FUNCTION public.enqueue_build_change()
    """)
    op.execute("""
        CREATE TRIGGER build_unresolved_tags_reject_truncate
            BEFORE TRUNCATE ON public.build_unresolved_tags
            FOR EACH STATEMENT
            EXECUTE FUNCTION public.capture_build_edit_trigger()
    """)
    op.execute("ANALYZE build_unresolved_tags")


def downgrade() -> None:
    op.execute("ALTER TABLE builds DISABLE TRIGGER USER")
    op.execute("""
        UPDATE builds b SET extra_info = build_history_snapshot_v1(b.id) #> '{build,extra_info}'
        WHERE EXISTS (SELECT 1 FROM build_unresolved_tags u WHERE u.build_id = b.id)
    """)
    op.execute("ALTER TABLE builds ENABLE TRIGGER USER")
    op.execute(_PREVIOUS_SNAPSHOT)
    op.drop_table("build_unresolved_tags")
