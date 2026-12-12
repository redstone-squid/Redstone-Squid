"""Keep door and extender timings on the build and drop the timing-variant tables.

Records read a door's timings from `door_timing_variants` whenever it had one, so timings
edited on the build never reached records. Each door's empty timing columns are filled
from its variant ("default" before "legacy"); values already on the build win because
they are the edited ones. Any other label, or any extender variant, was measured on
purpose, so the migration refuses rather than drop it.
"""

import sqlalchemy as sa
from alembic_utils.pg_function import PGFunction

from alembic import op

revision = "98cd9e9d4982"
down_revision = "c3e8b1a74d06"
branch_labels = None
depends_on = None

# Variant column -> entrance column.
_DOOR_TIMINGS = {
    "opening_time": "opening_time",
    "visible_opening_time": "opening_visible_time",
    "closing_time": "closing_time",
    "visible_closing_time": "closing_visible_time",
    "opening_reset_time": "opening_reset_time",
    "closing_reset_time": "closing_reset_time",
}
_EXTENDER_TIMINGS = ("retraction_time", "extension_time", "retraction_reset_time", "extension_reset_time")
_SNAPSHOT = "build_history_snapshot_v1(target_build_id bigint)"
_SNAPSHOT_NEW = "returns jsonb\n    LANGUAGE sql STABLE\n    SET timezone = 'UTC'\n    AS $$\nSELECT jsonb_build_object(\n    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info, 'width', b.width, 'height', b.height, 'depth', b.depth, 'reported_volume', b.reported_volume, 'reported_volume_approximate', b.reported_volume_approximate, 'dimensions_approximate', b.dimensions_approximate, 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', b.category, 'ai_generated', b.ai_generated, 'version_spec', b.version_spec, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url),\n    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', d.door_width, 'door_height', d.door_height, 'door_depth', d.door_depth, 'expansion', d.parameterization, 'normal_opening_time', d.opening_time, 'normal_closing_time', d.closing_time, 'visible_opening_time', d.opening_visible_time, 'visible_closing_time', d.closing_visible_time, 'opening_reset_time', d.opening_reset_time, 'closing_reset_time', d.closing_reset_time, 'normal_opening_time_approximate', d.opening_time_approximate, 'normal_closing_time_approximate', d.closing_time_approximate, 'visible_opening_time_approximate', d.opening_visible_time_approximate, 'visible_closing_time_approximate', d.closing_visible_time_approximate, 'opening_reset_time_approximate', d.opening_reset_time_approximate, 'closing_reset_time_approximate', d.closing_reset_time_approximate) FROM (SELECT e.*, door.orientation, door.parameterization FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),\n    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time) FROM public.extenders d WHERE d.build_id = b.id),\n    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'account_id', c.account_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),\n    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'account_id', c.account_id, 'account_source', c.account_source, 'proposed_account_id', c.proposed_account_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),\n    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'major_version', v.major_version, 'minor_version', v.minor_version, 'patch_number', v.patch_number, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),\n    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),\n    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),\n    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),\n    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)\n) || jsonb_strip_nulls(jsonb_build_object(\n    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance')\n)) FROM public.builds b WHERE b.id = target_build_id;\n$$"
_SNAPSHOT_OLD = "returns jsonb\n LANGUAGE sql\n STABLE\n SET \"TimeZone\" TO 'UTC'\nAS $function$\nSELECT jsonb_build_object(\n    'build', jsonb_build_object('submission_status', b.submission_status, 'extra_info', b.extra_info, 'width', b.width, 'height', b.height, 'depth', b.depth, 'reported_volume', b.reported_volume, 'reported_volume_approximate', b.reported_volume_approximate, 'dimensions_approximate', b.dimensions_approximate, 'completion_time', b.completion_time, 'submission_time', b.submission_time, 'category', b.category, 'ai_generated', b.ai_generated, 'version_spec', b.version_spec, 'completion_at', b.completion_at, 'completion_evidence', b.completion_evidence, 'description', b.description, 'submitter_account_id', b.submitter_account_id, 'display_name', b.display_name, 'server_address', b.server_address, 'server_coordinates', b.server_coordinates, 'server_command', b.server_command, 'source_submission_draft_id', b.source_submission_draft_id, 'sponsor_installation_id', b.sponsor_installation_id, 'sponsor_display_name', b.sponsor_display_name, 'sponsor_address', b.sponsor_address, 'sponsor_description', b.sponsor_description, 'sponsor_website_url', b.sponsor_website_url),\n    'doors', (SELECT jsonb_build_object('orientation', d.orientation, 'door_width', d.door_width, 'door_height', d.door_height, 'door_depth', d.door_depth, 'expansion', d.parameterization, 'normal_opening_time', d.opening_time, 'normal_closing_time', d.closing_time, 'visible_opening_time', d.opening_visible_time, 'visible_closing_time', d.closing_visible_time, 'opening_reset_time', d.opening_reset_time, 'closing_reset_time', d.closing_reset_time, 'normal_opening_time_approximate', d.opening_time_approximate, 'normal_closing_time_approximate', d.closing_time_approximate, 'visible_opening_time_approximate', d.opening_visible_time_approximate, 'visible_closing_time_approximate', d.closing_visible_time_approximate, 'opening_reset_time_approximate', d.opening_reset_time_approximate, 'closing_reset_time_approximate', d.closing_reset_time_approximate) FROM (SELECT e.*, door.orientation, door.parameterization FROM public.entrances e JOIN public.doors door USING (build_id)) d WHERE d.build_id = b.id),\n    'extenders', (SELECT jsonb_build_object('orientation', d.orientation, 'extension_length', d.extension_length, 'extender_type', d.extender_type, 'extension_time', d.extension_time, 'retraction_time', d.retraction_time) FROM public.extenders d WHERE d.build_id = b.id),\n    'creators', COALESCE((SELECT jsonb_agg(jsonb_build_object('alias_id', a.id, 'name', a.name, 'account_id', c.account_id) ORDER BY a.id) FROM public.build_credits c JOIN public.creator_aliases a ON a.id = c.alias_id WHERE c.build_id = b.id), '[]'::jsonb),\n    'credits', COALESCE((SELECT jsonb_agg(jsonb_build_object('credit_id', c.id, 'account_id', c.account_id, 'account_source', c.account_source, 'proposed_account_id', c.proposed_account_id, 'kind', c.kind, 'name', c.name, 'username', c.username, 'subject', c.subject, 'role', c.role, 'attribution', c.attribution, 'source_message_id', c.source_message_id, 'alias_id', c.alias_id) ORDER BY c.position) FROM public.build_credits c WHERE c.build_id = b.id), '[]'::jsonb),\n    'versions', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', v.id, 'edition', v.edition, 'major_version', v.major_version, 'minor_version', v.minor_version, 'patch_number', v.patch_number, 'data_version', v.data_version) ORDER BY v.id) FROM public.build_versions bv JOIN public.versions v ON v.id = bv.version_id WHERE bv.build_id = b.id), '[]'::jsonb),\n    'tags', COALESCE((SELECT jsonb_agg(jsonb_build_object('tag_id', r.tag_id, 'value_type', r.value_type, 'numeric_value', r.numeric_value::text, 'text_value', r.text_value, 'boolean_value', r.boolean_value, 'display_unit_key', r.display_unit_key, 'display_order', r.display_order, 'evidence', r.evidence, 'origin', r.origin, 'created_by_account_id', r.created_by_account_id) ORDER BY r.tag_id) FROM public.build_tag_assignments r  WHERE r.build_id = b.id), '[]'::jsonb),\n    'links', COALESCE((SELECT jsonb_agg(jsonb_build_object('url', r.url, 'media_type', r.media_type) ORDER BY r.media_type, r.url) FROM public.build_links r  WHERE r.build_id = b.id), '[]'::jsonb),\n    'source_messages', COALESCE((SELECT jsonb_agg(jsonb_build_object('message_id', r.message_id) ORDER BY r.position, r.message_id) FROM public.build_source_messages r  WHERE r.build_id = b.id), '[]'::jsonb),\n    'schematics', COALESCE((SELECT jsonb_agg(jsonb_build_object('id', r.id, 'file_sha256', r.file_sha256, 'is_primary', r.is_primary, 'original_filename', r.original_filename, 'uploaded_by_account_id', r.uploaded_by_account_id, 'visibility', r.visibility, 'license_code', r.license_code, 'rights_attested_at', r.rights_attested_at, 'rights_attested_by_account_id', r.rights_attested_by_account_id, 'published_at', r.published_at, 'withdrawn_at', r.withdrawn_at) ORDER BY r.id) FROM public.build_schematics r  WHERE r.build_id = b.id), '[]'::jsonb)\n) || jsonb_strip_nulls(jsonb_build_object(\n    'entrances', (SELECT jsonb_build_object('door_width', e.door_width, 'door_height', e.door_height, 'door_depth', e.door_depth, 'normal_opening_time', e.opening_time, 'normal_closing_time', e.closing_time, 'visible_opening_time', e.opening_visible_time, 'visible_closing_time', e.closing_visible_time, 'opening_reset_time', e.opening_reset_time, 'closing_reset_time', e.closing_reset_time, 'normal_opening_time_approximate', e.opening_time_approximate, 'normal_closing_time_approximate', e.closing_time_approximate, 'visible_opening_time_approximate', e.opening_visible_time_approximate, 'visible_closing_time_approximate', e.closing_visible_time_approximate, 'opening_reset_time_approximate', e.opening_reset_time_approximate, 'closing_reset_time_approximate', e.closing_reset_time_approximate) FROM public.entrances e WHERE e.build_id = b.id AND b.category = 'Entrance'),\n    'door_timing_variants', (\n        SELECT jsonb_agg(to_jsonb(v) - 'build_id' ORDER BY v.id)\n        FROM public.door_timing_variants v WHERE v.build_id = b.id\n    ),\n    'extender_timing_variants', (\n        SELECT jsonb_agg(to_jsonb(v) - 'build_id' ORDER BY v.id)\n        FROM public.extender_timing_variants v WHERE v.build_id = b.id\n    )\n)) FROM public.builds b WHERE b.id = target_build_id;\n$function$"


def _refuse_measured_variants() -> None:
    op.execute("LOCK TABLE entrances, door_timing_variants, extender_timing_variants IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM door_timing_variants WHERE label NOT IN ('default', 'legacy'))
                OR EXISTS (SELECT FROM extender_timing_variants)
            THEN
                RAISE EXCEPTION 'Measured timing variants exist; move them onto their builds first';
            END IF;
        END $$;
    """)


def _fill_entrances() -> None:
    differs = " OR ".join(f"e.{column} <> v.{name}" for name, column in _DOOR_TIMINGS.items())
    changed = op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM entrances e JOIN door_timing_variants v USING (build_id) "
            f"WHERE v.label = 'default' AND ({differs})"
        )
    )
    # Records used the default variant over the build, so these doors' standing may change.
    op.execute(
        sa.text(f"DO $$ BEGIN RAISE NOTICE '{changed} door(s) disagree with their default timing variant'; END $$")
    )
    # Backfill without generating build edits, as 7b6dc92e4fa1 did.
    op.execute("ALTER TABLE entrances DISABLE TRIGGER USER")
    assignments = ", ".join(f"{column} = coalesce(e.{column}, v.{name})" for name, column in _DOOR_TIMINGS.items())
    for label in ("default", "legacy"):
        op.execute(
            f"UPDATE entrances e SET {assignments} FROM door_timing_variants v "
            f"WHERE v.build_id = e.build_id AND v.label = '{label}'"
        )
    op.execute("ALTER TABLE entrances ENABLE TRIGGER USER")


def _enqueue_door_records() -> None:
    op.execute("""
        INSERT INTO public.record_recompute_queue (scope_key, build_kind, reasons)
        SELECT 'door', 'door', '["build_timings"]'::jsonb
        WHERE EXISTS (SELECT 1 FROM public.builds WHERE category = 'Door')
        ON CONFLICT (scope_key) DO UPDATE SET
            enqueued_at = now(), available_at = now(), attempts = 0,
            claimed_at = NULL, claim_token = NULL, last_error = NULL
    """)


def upgrade() -> None:
    _refuse_measured_variants()
    _fill_entrances()
    op.replace_entity(PGFunction(schema="public", signature=_SNAPSHOT, definition=_SNAPSHOT_NEW))
    op.drop_table("extender_timing_variants")
    op.drop_table("door_timing_variants")
    _enqueue_door_records()


def _create_variant_table(table: str, parent: str, columns: tuple[str, ...], comment: str) -> None:
    op.create_table(
        table,
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "build_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{parent}.build_id", name=f"{table}_build_id_fkey", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("label", sa.Text(), server_default=sa.text("'default'::text"), nullable=False),
        *(sa.Column(name, sa.BigInteger()) for name in columns),
        sa.UniqueConstraint("build_id", "label", name=f"{table}_build_label_key"),
        comment=comment,
    )
    op.execute(
        f"CREATE TRIGGER {table}_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE ON public.{table} "
        "FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change()"
    )


def downgrade() -> None:
    # The dropped rows only duplicated or predated the builds' own timings, so the tables return empty.
    _create_variant_table(
        "door_timing_variants",
        "doors",
        tuple(_DOOR_TIMINGS),
        "A measured door timing variant used for lexicographic fastest records.",
    )
    _create_variant_table(
        "extender_timing_variants",
        "extenders",
        _EXTENDER_TIMINGS,
        "A measured piston-extender timing variant used for fastest records.",
    )
    op.replace_entity(PGFunction(schema="public", signature=_SNAPSHOT, definition=_SNAPSHOT_OLD))
