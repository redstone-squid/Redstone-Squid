"""Store extender reset times on the build."""

import sqlalchemy as sa

from alembic import op

revision = "3fc73c87d193"
down_revision = "c41d7e9b2a05"
branch_labels = None
depends_on = None

_SNAPSHOT = """
CREATE OR REPLACE FUNCTION public.build_history_snapshot_v1(target_build_id bigint) RETURNS jsonb
    LANGUAGE sql STABLE
    SET "TimeZone" TO 'UTC'
    AS $$
SELECT jsonb_build_object(
    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info, 'width', b.width, 'height', b.height, 'depth', b.depth, 'reported_volume', b.reported_volume, 'reported_volume_approximate', b.reported_volume_approximate, 'dimensions_approximate', b.dimensions_approximate, 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', b.category, 'ai_generated', b.ai_generated, 'version_spec', b.version_spec, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url),
    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', d.door_width, 'door_height', d.door_height, 'door_depth', d.door_depth, 'expansion', d.parameterization, 'normal_opening_time', d.opening_time, 'normal_closing_time', d.closing_time, 'visible_opening_time', d.opening_visible_time, 'visible_closing_time', d.closing_visible_time, 'opening_reset_time', d.opening_reset_time, 'closing_reset_time', d.closing_reset_time, 'normal_opening_time_approximate', d.opening_time_approximate, 'normal_closing_time_approximate', d.closing_time_approximate, 'visible_opening_time_approximate', d.opening_visible_time_approximate, 'visible_closing_time_approximate', d.closing_visible_time_approximate, 'opening_reset_time_approximate', d.opening_reset_time_approximate, 'closing_reset_time_approximate', d.closing_reset_time_approximate) FROM (SELECT e.*, door.orientation, door.parameterization FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),
    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time) FROM public.extenders d WHERE d.build_id = b.id),
    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'account_id', c.account_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),
    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'account_id', c.account_id, 'account_source', c.account_source, 'proposed_account_id', c.proposed_account_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),
    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'major_version', v.major_version, 'minor_version', v.minor_version, 'patch_number', v.patch_number, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),
    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),
    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),
    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),
    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)
) || jsonb_strip_nulls(jsonb_build_object(
    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance')
)) FROM public.builds b WHERE b.id = target_build_id;
$$
"""
_OLD_TIMINGS = "'retraction_time', d.retraction_time) FROM public.extenders"
_NEW_TIMINGS = (
    "'retraction_time', d.retraction_time, 'extension_reset_time', d.extension_reset_time, "
    "'retraction_reset_time', d.retraction_reset_time) FROM public.extenders"
)


def upgrade() -> None:
    op.add_column("extenders", sa.Column("extension_reset_time", sa.BigInteger()))
    op.add_column("extenders", sa.Column("retraction_reset_time", sa.BigInteger()))
    op.execute(_SNAPSHOT.replace(_OLD_TIMINGS, _NEW_TIMINGS))


def downgrade() -> None:
    op.execute(_SNAPSHOT)
    op.drop_column("extenders", "retraction_reset_time")
    op.drop_column("extenders", "extension_reset_time")
