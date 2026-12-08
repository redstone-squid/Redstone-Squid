"""Integration coverage for the portable Alembic migration chain."""

import json
import runpy
from collections.abc import Iterator
from io import StringIO
from uuid import uuid4

import psycopg2
import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from pydantic import TypeAdapter
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import DBAPIError
from testcontainers.postgres import PostgresContainer

from squid.core.builds.application.inference import InferredSpec
from squid.core.builds.domain import BuildCategory, BuildSpec, DoorSpec, ExtenderSpec
from squid.core.builds.form import SubmissionOrigin
from squid.core.persistence.alembic_entities import current_entities
from squid.core.persistence.migration_history import (
    HISTORY_TABLE,
    adopt_script_digests,
    divergent_revisions,
    repair_script_digests,
    script_digest,
)
from squid.core.schematics.domain.models import SCHEMATIC_FILE_SCHEMA_MAX_BYTES
from squid.core.submissions.domain import (
    NormalizedSubmission,
    SchematicRightsPolicy,
    SubmissionSchematicVisibility,
    SubmissionTags,
    VerifiedSubmissionArtifacts,
)
from squid.core.submissions.infrastructure.finalization_payloads import decode_submission, encode_submission
from squid.core.submissions.payload_integrity import submission_payload_digest
from squid.worker.queue_health import QUEUE_HEALTH_STATEMENT

MIGRATION_DATABASE = "redstone_squid_migrations"
DYNAMIC_VOTING_REVISION = "4c9e7a2b1d63"
"""The migration whose downgrade path the drift test also exercises."""

NULLABLE_VOTE_THRESHOLDS_REVISION = "b2c3d4e5f6a8"
VOTE_OPTION_SPLIT_REVISION = "c41f7e2a9d58"
VOTE_SUBTYPE_INVARIANT_REVISION = "a9b5c8d3e6f0"
IDEMPOTENCY_CALLER_REVISION = "b0c6d9e4f7a1"
FINALIZATION_RESULT_METADATA_REVISION = "c1d7e0f5a8b2"
SCHEMATIC_RENDER_PROJECTION_REVISION = "e1f2a3b4c5d6"
SCHEMATIC_PUBLICATION_REVISION = "f8b9c0d1e2f3"
NOTIFICATION_DELIVERY_OWNER_REVISION = "b5d9f2a7c0e3"
NOTIFICATION_DELIVERY_OWNER_PARENT_REVISION = "a4c8e1f6b9d2"
IMMUTABLE_FINALIZATION_INPUT_REVISION = "c8e2a5b0d3f6"
QUEUE_CLAIM_CHECK_REVISION = "f3c6b9e4a1d7"
CANONICAL_TAG_KEYS_REVISION = "b2d47e9a6c13"
BUILD_SPEC_PAYLOADS_REVISION = "c9e1f47a2b85"
BUILD_EDIT_SPEC_NAMES_REVISION = "d4a8b3c61e07"
SUBMISSION_SPEC_PAYLOAD_REVISION = "e7c2a9d41f36"

pytestmark = pytest.mark.filterwarnings("ignore:Expression #.* detected to include an operator clause:UserWarning")
"""Autogenerate cannot compare an index expression carrying an operator class.

`search_document_filters_text_prefix_idx` declares `text_pattern_ops` inline in
`squid/core/search/models.py`. Suppress the comparison warning for that known limitation;
these drift checks do not verify the skipped index expression.
"""


@pytest.fixture
def migration_database_url(postgres_container: PostgresContainer) -> Iterator[str]:
    """Create an isolated database for applying the complete migration chain."""
    admin_url = postgres_container.get_connection_url(driver="psycopg2")
    admin_dsn = admin_url.replace("postgresql+psycopg2://", "postgresql://")
    connection = psycopg2.connect(admin_dsn)
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute(f'CREATE DATABASE "{MIGRATION_DATABASE}"')
    finally:
        connection.close()

    migration_url = admin_url.rsplit("/", maxsplit=1)[0] + f"/{MIGRATION_DATABASE}"
    try:
        yield migration_url
    finally:
        connection = psycopg2.connect(admin_dsn)
        try:
            connection.autocommit = True
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = %s AND pid <> pg_backend_pid()",
                    (MIGRATION_DATABASE,),
                )
                cursor.execute(f'DROP DATABASE "{MIGRATION_DATABASE}"')
        finally:
            connection.close()


def test_migrations_create_schema_without_drift(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check a fresh schema, downgrade through dynamic voting, and upgrade without drift.

    Reuse the migrated database to exercise both directions of the chain.
    """
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")

    command.upgrade(config, "head")
    command.check(config)
    # Expressed relative to the migration under test rather than by naming whichever
    # revision currently precedes it, so inserting an earlier revision cannot silently
    # retarget this to undo a different migration.
    command.downgrade(config, f"{DYNAMIC_VOTING_REVISION}-1")

    downgrade_engine = create_engine(migration_database_url)
    try:
        with downgrade_engine.connect() as connection:
            assert connection.execute(text("SELECT to_regclass('public.generic_vote_sessions')")).scalar_one() is None
            option_columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'vote_session_options'"
                    )
                ).scalars()
            )
            assert {"identifier", "guild_id", "label"}.isdisjoint(option_columns)
    finally:
        downgrade_engine.dispose()

    command.upgrade(config, "head")
    command.check(config)

    engine = create_engine(migration_database_url)
    try:
        with engine.connect() as connection:
            function_names = set(
                connection.execute(
                    text(
                        "SELECT proname FROM pg_proc "
                        "JOIN pg_namespace ON pg_namespace.oid = pg_proc.pronamespace "
                        "WHERE pg_namespace.nspname = 'public' AND prokind = 'f'"
                    )
                ).scalars()
            )
            outdated_messages_function = connection.execute(
                text("SELECT to_regprocedure('public.get_outdated_messages(bigint)')")
            ).scalar_one()
            trigger_names = set(
                connection.execute(
                    text(
                        "SELECT tgname FROM pg_trigger "
                        "JOIN pg_class ON pg_class.oid = pg_trigger.tgrelid "
                        "JOIN pg_namespace ON pg_namespace.oid = pg_class.relnamespace "
                        "WHERE pg_namespace.nspname = 'public' AND NOT tgisinternal"
                    )
                ).scalars()
            )
            option_table = connection.execute(text("SELECT to_regclass('public.vote_session_options')")).scalar_one()
            legacy_record_table = connection.execute(
                text("SELECT to_regclass('public.smallest_door_records')")
            ).scalar_one()
            legacy_record_routines = set(
                connection.execute(
                    text(
                        "SELECT proname FROM pg_proc "
                        "JOIN pg_namespace ON pg_namespace.oid = pg_proc.pronamespace "
                        "WHERE pg_namespace.nspname = 'public' "
                        "AND proname IN ("
                        "'enqueue_legacy_record_search_projection', "
                        "'rebuild_smallest_door_records', "
                        "'refresh_smallest_after_door_delete', "
                        "'refresh_smallest_for_door_insert', "
                        "'trg_refresh_smallest_door', "
                        "'trg_refresh_smallest_door_from_builds'"
                        ")"
                    )
                ).scalars()
            )
            legacy_tag_tables = {
                table_name: connection.execute(text(f"SELECT to_regclass('public.{table_name}')")).scalar_one()
                for table_name in (
                    "build_restrictions",
                    "build_types",
                    "restriction_aliases",
                    "restrictions",
                    "types",
                )
            }
            legacy_tag_routines = {
                signature: connection.execute(text(f"SELECT to_regprocedure('public.{signature}')")).scalar_one()
                for signature in ("find_restriction_ids(text[])", "sync_new_restriction()")
            }
            full_recompute_queued = connection.execute(
                text(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM record_recompute_queue "
                    "WHERE scope_key = 'door' "
                    "AND reasons @> '[\"incremental_records\"]'::jsonb"
                    ")"
                )
            ).scalar_one()
            queue_health_before = {row.queue: row for row in connection.execute(QUEUE_HEALTH_STATEMENT).mappings()}
            connection.execute(
                text(
                    "INSERT INTO discord_sync_queue (resource_kind, source_key, claimed_at, claim_token) "
                    "VALUES ('vote_session', 'expired-health-claim', now() - interval '6 minutes', gen_random_uuid())"
                )
            )
            queue_health_after = {row.queue: row for row in connection.execute(QUEUE_HEALTH_STATEMENT).mappings()}
            connection.execute(text("INSERT INTO server_settings (server_id) VALUES (999)"))
            # A post records only the generation it was rendered at; what it *should*
            # show lives on the queue row, so staleness is a join rather than a desired
            # revision written onto the post by a trigger.
            seeded_generation = connection.execute(
                text(
                    "INSERT INTO discord_sync_queue (resource_kind, source_key) "
                    "VALUES ('build', '42') RETURNING generation"
                )
            ).scalar_one()
            connection.execute(
                text("INSERT INTO messages (id, guild_id, channel_id, author_id) VALUES (100, 999, 200, 300)")
            )
            connection.execute(
                text(
                    "INSERT INTO discord_posts ("
                    "message_id, channel_id, resource_kind, resource_key, surface, applied_revision"
                    ") VALUES (100, 200, 'build', '42', 'build_card', 0)"
                )
            )
            stale_post = connection.execute(
                text(
                    "SELECT p.applied_revision < q.generation "
                    "FROM discord_posts p JOIN discord_sync_queue q "
                    "ON q.resource_kind = p.resource_kind AND q.source_key = p.resource_key "
                    "WHERE p.message_id = 100"
                )
            ).scalar_one()
            reissued_generation = connection.execute(
                text(
                    "UPDATE discord_sync_queue "
                    "SET action = 'delete', enqueued_at = enqueued_at + interval '1 second' "
                    "WHERE resource_kind = 'build' AND source_key = '42' RETURNING generation"
                )
            ).scalar_one()
    finally:
        engine.dispose()

    expected_functions = {
        entity.signature.partition("(")[0] for entity in current_entities() if type(entity).__name__ == "PGFunction"
    }
    expected_triggers = {entity.signature for entity in current_entities() if type(entity).__name__ == "PGTrigger"}
    assert expected_functions <= function_names
    assert outdated_messages_function is None
    assert trigger_names == expected_triggers
    assert option_table == "vote_session_options"
    assert legacy_record_table is None
    assert legacy_record_routines == set()
    assert set(legacy_tag_tables.values()) == {None}
    assert set(legacy_tag_routines.values()) == {None}
    assert full_recompute_queued is True
    assert set(queue_health_before) == {
        "discord_sync",
        "door_range_recomputation",
        "domain_events.build_embeddings",
        "domain_events.core",
        "domain_events.discord",
        "notification_deliveries",
        "record_recomputation",
        "schematic_jobs",
        "schematic_renders",
        "search_embeddings",
        "search_projections",
    }
    assert queue_health_after["discord_sync"].ready == queue_health_before["discord_sync"].ready + 1
    assert queue_health_after["discord_sync"].in_flight == queue_health_before["discord_sync"].in_flight
    # Sequence values are not fixed. A lower applied revision is stale; this direct
    # UPDATE changes action and enqueue time without issuing a new generation.
    assert stale_post is True
    assert reissued_generation == seeded_generation


def test_notification_delivery_owner_migration_rejects_corruption_and_downgrades(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Require each delivery to belong to the same account as its notification.

    Upgrade rejects existing ownership mismatches; downgrade restores the foreign key
    that checked only whether the notification existed.
    """
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{NOTIFICATION_DELIVERY_OWNER_REVISION}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            owner_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            other_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            event_id = connection.execute(
                text(
                    "INSERT INTO domain_events (event_type, aggregate_kind, aggregate_id) "
                    "VALUES ('build.confirmed', 'build', 42) RETURNING id"
                )
            ).scalar_one()
            notification_id = connection.execute(
                text(
                    "INSERT INTO notifications (account_id, event_id, source_key, kind, payload, web_visible) "
                    "VALUES (:owner_id, :event_id, 'event:migration:owner', 'build_confirmed', "
                    "'{\"build_id\": 42}'::jsonb, true) RETURNING id"
                ),
                {"owner_id": owner_id, "event_id": event_id},
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO notification_deliveries (notification_id, account_id) "
                    "VALUES (:notification_id, :other_id)"
                ),
                {"notification_id": notification_id, "other_id": other_id},
            )

        # Simulate a process that completed the autocommitted concurrent index build but
        # stopped before Alembic attached the constraint or advanced the revision.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(
                text("CREATE UNIQUE INDEX CONCURRENTLY notifications_id_account_key ON notifications (id, account_id)")
            )

        with pytest.raises(DBAPIError, match="ownership mismatch blocks composite foreign key"):
            command.upgrade(config, NOTIFICATION_DELIVERY_OWNER_REVISION)

        with engine.connect() as connection:
            constraint_names = set(
                connection.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conname IN ("
                        "'notifications_id_account_key', "
                        "'notification_deliveries_notification_id_fkey', "
                        "'notification_deliveries_notification_owner_fkey')"
                    )
                ).scalars()
            )
            interrupted_index = connection.execute(
                text("SELECT to_regclass('public.notifications_id_account_key')")
            ).scalar_one()
        assert constraint_names == {"notification_deliveries_notification_id_fkey"}
        assert interrupted_index == "notifications_id_account_key"

        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE notification_deliveries SET account_id = :owner_id WHERE notification_id = :notification_id"
                ),
                {"owner_id": owner_id, "notification_id": notification_id},
            )
        command.upgrade(config, NOTIFICATION_DELIVERY_OWNER_REVISION)

        with engine.connect() as connection:
            constraints = {
                row.conname: row
                for row in connection.execute(
                    text(
                        "SELECT conname, convalidated, condeferrable, condeferred, pg_get_constraintdef(oid) AS definition "
                        "FROM pg_constraint WHERE conname IN ("
                        "'notifications_id_account_key', "
                        "'notification_deliveries_notification_id_fkey', "
                        "'notification_deliveries_notification_owner_fkey')"
                    )
                )
            }
        assert set(constraints) == {
            "notifications_id_account_key",
            "notification_deliveries_notification_owner_fkey",
        }
        owner_constraint = constraints["notification_deliveries_notification_owner_fkey"]
        assert owner_constraint.convalidated is True
        assert owner_constraint.condeferrable is True
        assert owner_constraint.condeferred is True
        assert "ON DELETE CASCADE" in owner_constraint.definition

        def commit_mismatched_owner() -> None:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE notification_deliveries SET account_id = :other_id "
                        "WHERE notification_id = :notification_id"
                    ),
                    {"notification_id": notification_id, "other_id": other_id},
                )
                # Initially deferred means multi-statement account merges can move the parent
                # and child before commit; a transaction that ends mismatched still fails.
                assert (
                    connection.execute(
                        text("SELECT account_id FROM notification_deliveries WHERE notification_id = :notification_id"),
                        {"notification_id": notification_id},
                    ).scalar_one()
                    == other_id
                )

        with pytest.raises(DBAPIError, match="notification_deliveries_notification_owner_fkey"):
            commit_mismatched_owner()

        command.downgrade(config, f"{NOTIFICATION_DELIVERY_OWNER_REVISION}-1")
        with engine.connect() as connection:
            downgraded_constraints = {
                row.conname: row.definition
                for row in connection.execute(
                    text(
                        "SELECT conname, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
                        "WHERE conname IN ('notifications_id_account_key', "
                        "'notification_deliveries_notification_id_fkey', "
                        "'notification_deliveries_notification_owner_fkey')"
                    )
                )
            }
        assert set(downgraded_constraints) == {"notification_deliveries_notification_id_fkey"}
        assert "ON DELETE CASCADE" in downgraded_constraints["notification_deliveries_notification_id_fkey"]
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT to_regclass('public.notifications_id_account_key')")).scalar_one()
                is None
            )
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE notification_deliveries SET account_id = :other_id WHERE notification_id = :id"),
                {"other_id": other_id, "id": notification_id},
            )
        with (
            pytest.raises(DBAPIError, match="notification_deliveries_notification_id_fkey"),
            engine.begin() as connection,
        ):
            connection.execute(
                text("UPDATE notification_deliveries SET notification_id = 999999 WHERE notification_id = :id"),
                {"id": notification_id},
            )
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM notifications WHERE id = :notification_id"),
                {"notification_id": notification_id},
            )
            assert (
                connection.execute(
                    text("SELECT count(*) FROM notification_deliveries WHERE notification_id = :notification_id"),
                    {"notification_id": notification_id},
                ).scalar_one()
                == 0
            )
    finally:
        engine.dispose()


def test_notification_delivery_owner_offline_sql_preserves_safe_ddl_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Build the supporting index and validate ownership before removing the old foreign key."""
    monkeypatch.setenv("SQUID_DATABASE_URL", "postgresql+asyncpg://squid:squid@localhost/squid")
    output = StringIO()
    config = Config(toml_file="pyproject.toml", output_buffer=output)

    command.upgrade(
        config,
        f"{NOTIFICATION_DELIVERY_OWNER_PARENT_REVISION}:{NOTIFICATION_DELIVERY_OWNER_REVISION}",
        sql=True,
    )

    sql = output.getvalue()
    concurrent_index = sql.index("CREATE UNIQUE INDEX CONCURRENTLY notifications_id_account_key")
    attach_constraint = sql.index("UNIQUE USING INDEX notifications_id_account_key")
    not_valid = sql.index("NOT VALID")
    validate_constraint = sql.index("VALIDATE CONSTRAINT notification_deliveries_notification_owner_fkey")
    drop_legacy = sql.index("DROP CONSTRAINT notification_deliveries_notification_id_fkey")
    assert concurrent_index < not_valid < validate_constraint < attach_constraint < drop_legacy


def test_applied_schematic_render_projection_migration_upgrades_and_downgrades(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The applied historical revision retains its filename and reversible schema contract."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{SCHEMATIC_RENDER_PROJECTION_REVISION}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            # Historical revisions import current trigger bodies, which require newer columns.
            # Isolate this schema migration from those unrelated delivery triggers.
            connection.execute(text("ALTER TABLE builds DISABLE TRIGGER builds_emit_domain_event"))
            connection.execute(text("ALTER TABLE builds DISABLE TRIGGER builds_enqueue_discord_sync"))
            connection.execute(text("ALTER TABLE builds DISABLE TRIGGER builds_enqueue_search"))
            user_id = connection.execute(
                text("INSERT INTO users (discord_id) VALUES (1830001) RETURNING id")
            ).scalar_one()
            build_id = connection.execute(
                text(
                    "INSERT INTO builds (submission_status, submitter_user_id, ai_generated) "
                    "VALUES (0, :user_id, false) RETURNING id"
                ),
                {"user_id": user_id},
            ).scalar_one()
            digest = "a" * 64
            connection.execute(
                text(
                    "INSERT INTO schematic_files (sha256, data, byte_size, source_format) "
                    "VALUES (:digest, :data, 1, 'litematic')"
                ),
                {"digest": digest, "data": b"x"},
            )
            schematic_id = connection.execute(
                text(
                    "INSERT INTO build_schematics ("
                    "build_id, file_sha256, is_primary, width, height, length, "
                    "allocated_width, allocated_height, allocated_length, block_count, bounding_volume, "
                    "entity_count, palette_size, region_names, signs, analyzer_version, analysis_schema_version"
                    ") VALUES ("
                    ":build_id, :digest, true, 1, 1, 1, 1, 1, 1, 1, 1, 0, 1, ARRAY['Main'], "
                    "'[]'::jsonb, 'migration-test', 1"
                    ") RETURNING id"
                ),
                {"build_id": build_id, "digest": digest},
            ).scalar_one()
            render_id = connection.execute(
                text(
                    "INSERT INTO schematic_renders ("
                    "build_schematic_id, recipe_hash, url, width, height, byte_size"
                    ") VALUES (:schematic_id, :recipe, 'https://example.invalid/preview.png', 1, 1, 1) "
                    "RETURNING id"
                ),
                {"schematic_id": schematic_id, "recipe": "b" * 64},
            ).scalar_one()

        command.upgrade(config, SCHEMATIC_RENDER_PROJECTION_REVISION)
        with engine.begin() as connection:
            render_columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'schematic_renders'"
                    )
                ).scalars()
            )
            assert "object_key" in render_columns
            assert connection.execute(text("SELECT build_id FROM schematic_render_queue")).scalars().all() == [build_id]
            connection.execute(
                text("UPDATE schematic_renders SET object_key = 'renders/migrated.png' WHERE id = :id"),
                {"id": render_id},
            )
            assert (
                connection.execute(
                    text("SELECT object_key FROM schematic_renders WHERE id = :id"), {"id": render_id}
                ).scalar_one()
                == "renders/migrated.png"
            )

        command.downgrade(config, f"{SCHEMATIC_RENDER_PROJECTION_REVISION}-1")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT to_regclass('public.schematic_render_queue')")).scalar_one() is None
            downgraded_columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'schematic_renders'"
                    )
                ).scalars()
            )
            assert "object_key" not in downgraded_columns
    finally:
        engine.dispose()


def test_schematic_file_schema_ceiling_agrees_with_its_migration(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, SCHEMATIC_PUBLICATION_REVISION)
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            constraint = connection.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'schematic_files_size_bounded'"
                )
            ).scalar_one()
            assert str(SCHEMATIC_FILE_SCHEMA_MAX_BYTES) in constraint
            connection.execute(
                text(
                    "INSERT INTO schematic_files (sha256, data, byte_size, source_format) "
                    "VALUES (:digest, :data, :byte_size, 'litematic')"
                ),
                {"digest": "c" * 64, "data": b"x", "byte_size": SCHEMATIC_FILE_SCHEMA_MAX_BYTES},
            )

        with engine.connect() as connection, pytest.raises(DBAPIError):
            connection.execute(
                text(
                    "INSERT INTO schematic_files (sha256, data, byte_size, source_format) "
                    "VALUES (:digest, :data, :byte_size, 'litematic')"
                ),
                {"digest": "d" * 64, "data": b"x", "byte_size": SCHEMATIC_FILE_SCHEMA_MAX_BYTES + 1},
            )
    finally:
        engine.dispose()


def test_nullable_vote_thresholds_migrate_sentinels_in_both_directions(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The generic-poll sentinels become NULL and are restored by downgrade."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{NULLABLE_VOTE_THRESHOLDS_REVISION}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            # Historical revisions import current trigger bodies, which require newer columns.
            # Isolate this schema migration from those unrelated delivery triggers.
            connection.execute(text("ALTER TABLE vote_sessions DISABLE TRIGGER vote_sessions_enqueue_discord_sync"))
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(text("INSERT INTO server_settings (server_id) VALUES (503)"))
            vote_session_id = connection.execute(
                text(
                    "INSERT INTO vote_sessions "
                    "(status, result, author_account_id, kind, pass_threshold, fail_threshold) "
                    "VALUES ('open', 'pending', :author, 'generic', 32767, -32768) RETURNING id"
                ),
                {"author": account_id},
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO generic_vote_sessions "
                    "(vote_session_id, guild_id, question, visibility, deadline) "
                    "VALUES (:id, 503, 'Migration?', 'anonymous_live', now() + interval '1 hour')"
                ),
                {"id": vote_session_id},
            )

        command.upgrade(config, NULLABLE_VOTE_THRESHOLDS_REVISION)
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT pass_threshold, fail_threshold FROM vote_sessions WHERE id = :id"),
                {"id": vote_session_id},
            ).one() == (None, None)
            with pytest.raises(DBAPIError):
                connection.execute(
                    text("UPDATE vote_sessions SET pass_threshold = 1, fail_threshold = -1 WHERE id = :id"),
                    {"id": vote_session_id},
                )
            connection.rollback()

        command.downgrade(config, f"{NULLABLE_VOTE_THRESHOLDS_REVISION}-1")
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT pass_threshold, fail_threshold FROM vote_sessions WHERE id = :id"),
                {"id": vote_session_id},
            ).one() == (32767, -32768)
    finally:
        engine.dispose()


def test_vote_option_split_collapses_aliases_and_keeps_ballots_in_both_directions(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Aliases of one option become one option row, and ballots keep the emoji they were cast with."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{VOTE_OPTION_SPLIT_REVISION}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE vote_sessions DISABLE TRIGGER vote_sessions_enqueue_discord_sync"))
            connection.execute(text("ALTER TABLE votes DISABLE TRIGGER votes_enqueue_discord_sync"))
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(text("INSERT INTO server_settings (server_id) VALUES (503)"))
            session_id = connection.execute(
                text(
                    "INSERT INTO vote_sessions (status, result, author_account_id, kind, pass_threshold, fail_threshold)"
                    " VALUES ('open', 'pending', :author, 'delete_log', 3, -3) RETURNING id"
                ),
                {"author": account_id},
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO delete_log_vote_sessions"
                    " (vote_session_id, target_message_id, target_channel_id, target_server_id)"
                    " VALUES (:id, 1, 2, 503)"
                ),
                {"id": session_id},
            )
            connection.execute(
                text(
                    "INSERT INTO vote_session_options (vote_session_id, identifier, guild_id, emoji, choice, position)"
                    " VALUES (:id, 'approve', NULL, '👍', 'approve', 0), (:id, 'deny', NULL, '👎', 'deny', 1),"
                    " (:id, 'approve', 503, '✅', 'approve', 0), (:id, 'deny', 503, '❌', 'deny', 1)"
                ),
                {"id": session_id},
            )
            connection.execute(
                text(
                    "INSERT INTO votes (vote_session_id, account_id, guild_id, option_alias_id, weight)"
                    " SELECT :id, :account, 503, id, 2 FROM vote_session_options WHERE emoji = '✅'"
                ),
                {"id": session_id, "account": account_id},
            )

        command.upgrade(config, VOTE_OPTION_SPLIT_REVISION)
        with engine.connect() as connection:
            options = connection.execute(
                text("SELECT identifier, choice, position FROM vote_session_options ORDER BY position")
            ).all()
            aliases = connection.execute(
                text("SELECT option_identifier, guild_id, emoji FROM vote_session_option_aliases ORDER BY id")
            ).all()
            ballot = connection.execute(text("SELECT option_identifier, guild_id, emoji, weight FROM votes")).one()
        assert options == [("approve", "approve", 0), ("deny", "deny", 1)]
        assert aliases == [("approve", None, "👍"), ("deny", None, "👎"), ("approve", 503, "✅"), ("deny", 503, "❌")]
        assert ballot == ("approve", 503, "✅", 2)

        command.downgrade(config, f"{VOTE_OPTION_SPLIT_REVISION}-1")
        with engine.connect() as connection:
            restored = connection.execute(
                text(
                    "SELECT o.identifier, o.guild_id, o.emoji, v.weight FROM votes v"
                    " JOIN vote_session_options o ON o.id = v.option_alias_id"
                )
            ).one()
            rows = connection.execute(text("SELECT count(*) FROM vote_session_options")).scalar_one()
        assert restored == ("approve", 503, "✅", 2)
        assert rows == 4
    finally:
        engine.dispose()


def test_queue_claim_check_migration_gives_tokenless_claims_a_token(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A claim made by code from before claim tokens must not block adding the claim check."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{QUEUE_CLAIM_CHECK_REVISION}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO record_recompute_queue (scope_key, build_kind, claimed_at) "
                    "VALUES ('door', 'door', now()) "
                    "ON CONFLICT (scope_key) DO UPDATE SET claimed_at = now(), claim_token = NULL"
                )
            )

        command.upgrade(config, QUEUE_CLAIM_CHECK_REVISION)
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT claim_token IS NOT NULL FROM record_recompute_queue WHERE scope_key = 'door'")
            ).scalar_one()
    finally:
        engine.dispose()


def test_vote_subtype_invariant_upgrade_rejects_existing_incoherence(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject existing voting sessions without the detail row required by their kind."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{VOTE_SUBTYPE_INVARIANT_REVISION}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO vote_sessions "
                    "(status, result, author_account_id, kind, pass_threshold, fail_threshold) "
                    "VALUES ('open', 'pending', :author, 'generic', NULL, NULL)"
                ),
                {"author": account_id},
            )

        with pytest.raises(DBAPIError, match="cannot enforce vote session subtype kinds"):
            command.upgrade(config, VOTE_SUBTYPE_INVARIANT_REVISION)
    finally:
        engine.dispose()


def test_vote_subtype_invariant_downgrade_removes_triggers_and_function(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The aggregate invariant is fully reversible when rolling back its revision."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, VOTE_SUBTYPE_INVARIANT_REVISION)
    command.downgrade(config, f"{VOTE_SUBTYPE_INVARIANT_REVISION}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT to_regprocedure('public.enforce_vote_session_kind_subtype()')")
                ).scalar_one()
                is None
            )
            triggers = set(
                connection.execute(
                    text(
                        "SELECT tgname FROM pg_trigger "
                        "JOIN pg_class ON pg_class.oid = pg_trigger.tgrelid "
                        "WHERE tgname LIKE '%_kind_subtype_check' AND NOT tgisinternal"
                    )
                ).scalars()
            )
            assert triggers == set()
    finally:
        engine.dispose()


def test_idempotency_caller_migration_dual_writes_and_downgrades(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Old and new API binaries share one caller namespace during the rollout window."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{IDEMPOTENCY_CALLER_REVISION}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO idempotency_requests "
                    "(id, principal, idempotency_key, request_fingerprint, method, route, expires_at) VALUES "
                    "('11111111-1111-4111-8111-111111111111', 'account:old', 'old', '\\x01', "
                    "'POST', '/v1/builds', now() + interval '1 day')"
                )
            )

        command.upgrade(config, IDEMPOTENCY_CALLER_REVISION)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO idempotency_requests "
                    "(id, caller, idempotency_key, request_fingerprint, method, route, expires_at) VALUES "
                    "('22222222-2222-4222-8222-222222222222', 'account:new', 'new', '\\x02', "
                    "'DELETE', '/v1/builds/2', now() + interval '1 day')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO idempotency_requests "
                    "(id, principal, idempotency_key, request_fingerprint, method, route, expires_at) VALUES "
                    "('33333333-3333-4333-8333-333333333333', 'account:old-rolling', 'rolling', '\\x03', "
                    "'PATCH', '/v1/builds/3', now() + interval '1 day')"
                )
            )
            identities = connection.execute(
                text("SELECT principal, caller FROM idempotency_requests ORDER BY id")
            ).all()
            assert identities == [
                ("account:old", "account:old"),
                ("account:new", "account:new"),
                ("account:old-rolling", "account:old-rolling"),
            ]

        with engine.connect() as connection:
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "INSERT INTO idempotency_requests "
                        "(id, caller, idempotency_key, request_fingerprint, method, route, expires_at) VALUES "
                        "('44444444-4444-4444-8444-444444444444', 'account:bad', 'bad', '\\x04', "
                        "'TRACE', '/v1/builds', now() + interval '1 day')"
                    )
                )
            connection.rollback()

        command.downgrade(config, f"{IDEMPOTENCY_CALLER_REVISION}-1")
        with engine.connect() as connection:
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'idempotency_requests'"
                    )
                ).scalars()
            )
            assert "caller" not in columns
            assert set(connection.execute(text("SELECT principal FROM idempotency_requests")).scalars()) == {
                "account:old",
                "account:new",
                "account:old-rolling",
            }
    finally:
        engine.dispose()


def test_idempotency_caller_cleanup_preserves_reservations_and_downgrades(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    revision = "e34951e27320"
    command.upgrade(config, f"{revision}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO idempotency_requests "
                    "(id, caller, principal, idempotency_key, request_fingerprint, method, route, state, "
                    "response_status, response_headers, response_body_ciphertext, response_body_key_id, "
                    "response_body_nonce, completed_at, expires_at) VALUES "
                    "(:id, 'account:old', 'account:old', 'saved', decode('01', 'hex'), 'POST', '/builds', "
                    "'completed', 201, '{\"content-type\":\"application/json\"}'::jsonb, "
                    "decode('02', 'hex'), 'test-key', decode('03', 'hex'), now(), now() + interval '1 day')"
                ),
                {"id": uuid4()},
            )
            saved = dict(connection.execute(text("SELECT * FROM idempotency_requests")).mappings().one())
            saved.pop("principal")

        command.upgrade(config, revision)
        with engine.begin() as connection:
            assert dict(connection.execute(text("SELECT * FROM idempotency_requests")).mappings().one()) == saved
            connection.execute(
                text(
                    "INSERT INTO idempotency_requests "
                    "(id, caller, idempotency_key, request_fingerprint, method, route, expires_at) VALUES "
                    "(:id, 'account:new', 'saved', decode('04', 'hex'), 'PATCH', '/builds/1', "
                    "now() + interval '1 day')"
                ),
                {"id": uuid4()},
            )

        # The surviving caller constraint must still exclude duplicate reservations.
        with engine.connect() as connection:
            with pytest.raises(DBAPIError, match="idempotency_requests_caller_key"):
                connection.execute(
                    text(
                        "INSERT INTO idempotency_requests "
                        "(id, caller, idempotency_key, request_fingerprint, method, route, expires_at) VALUES "
                        "(:id, 'account:new', 'saved', decode('05', 'hex'), 'POST', '/builds', "
                        "now() + interval '1 day')"
                    ),
                    {"id": uuid4()},
                )
            connection.rollback()

        command.downgrade(config, f"{revision}-1")
        with engine.connect() as connection:
            rows = connection.execute(text("SELECT * FROM idempotency_requests ORDER BY caller")).mappings().all()
            assert len(rows) == 2
            assert all(row["principal"] == row["caller"] for row in rows)
            restored = dict(rows[1])
            restored.pop("principal")
            assert restored == saved
            assert (
                connection.execute(
                    text(
                        "SELECT is_nullable FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'idempotency_requests' "
                        "AND column_name = 'principal'"
                    )
                ).scalar_one()
                == "NO"
            )
            assert (
                connection.execute(
                    text("SELECT count(*) FROM pg_constraint WHERE conname = 'idempotency_requests_principal_key'")
                ).scalar_one()
                == 1
            )

        command.upgrade(config, revision)
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM idempotency_requests")).scalar_one() == 2
    finally:
        engine.dispose()


def test_finalization_result_metadata_migration_expands_and_downgrades(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The migration makes legacy result metadata nullable; downgrade restores both NOT NULL constraints."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{FINALIZATION_RESULT_METADATA_REVISION}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.connect() as connection:
            before = {
                str(row[0]): str(row[1])
                for row in connection.execute(
                    text(
                        "SELECT column_name, is_nullable FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'submission_finalization_results' "
                        "AND column_name IN ('target_key', 'provenance')"
                    )
                )
            }
            assert before == {"target_key": "NO", "provenance": "NO"}

        command.upgrade(config, FINALIZATION_RESULT_METADATA_REVISION)
        with engine.connect() as connection:
            expanded = {
                str(row[0]): str(row[1])
                for row in connection.execute(
                    text(
                        "SELECT column_name, is_nullable FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'submission_finalization_results' "
                        "AND column_name IN ('target_key', 'provenance')"
                    )
                )
            }
            assert expanded == {"target_key": "YES", "provenance": "YES"}

        command.downgrade(config, f"{FINALIZATION_RESULT_METADATA_REVISION}-1")
        with engine.connect() as connection:
            downgraded = {
                str(row[0]): str(row[1])
                for row in connection.execute(
                    text(
                        "SELECT column_name, is_nullable FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'submission_finalization_results' "
                        "AND column_name IN ('target_key', 'provenance')"
                    )
                )
            }
            assert downgraded == before
    finally:
        engine.dispose()


@pytest.mark.parametrize("legacy_metadata", [False, True])
def test_finalization_result_metadata_contract_preserves_build_identity(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    legacy_metadata: bool,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    revision = "f45a62f38431"
    command.upgrade(config, f"{revision}-1")
    engine = create_engine(migration_database_url)
    draft_id, job_id = uuid4(), uuid4()
    try:
        with engine.begin() as connection:
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO submission_drafts "
                    "(id, owner_account_id, schema_id, schema_revision, category, revision, status, answers, "
                    "origin, expires_at) VALUES (:id, :owner, 'build_submission.v1', 1, 'other', 7, 'processing', "
                    "'{}'::jsonb, 'web', now() + interval '7 days')"
                ),
                {"id": draft_id, "owner": account_id},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_jobs "
                    "(id, draft_id, draft_revision, payload, payload_sha256, status, completed_at, attention_issues) "
                    "VALUES (:id, :draft, 7, '{}'::jsonb, :digest, 'completed', now(), '[]'::jsonb)"
                ),
                {"id": job_id, "draft": draft_id, "digest": "a" * 64},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_results (job_id, build_id, target_key, provenance) "
                    "VALUES (:job, 41, :target, CAST(:provenance AS jsonb))"
                ),
                {
                    "job": job_id,
                    "target": "postgres_builds" if legacy_metadata else None,
                    "provenance": json.dumps({"source_draft_id": str(draft_id)}) if legacy_metadata else None,
                },
            )
            original = connection.execute(
                text("SELECT job_id, build_id, created_at FROM submission_finalization_results")
            ).one()

        for _ in range(2):
            command.upgrade(config, revision)
            with engine.connect() as connection:
                columns = set(
                    connection.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = 'submission_finalization_results'"
                        )
                    ).scalars()
                )
                assert columns == {"job_id", "build_id", "created_at"}
                assert (
                    connection.execute(
                        text("SELECT job_id, build_id, created_at FROM submission_finalization_results")
                    ).one()
                    == original
                )
            command.downgrade(config, f"{revision}-1")
            with engine.connect() as connection:
                assert connection.execute(
                    text("SELECT target_key, provenance FROM submission_finalization_results")
                ).one() == (None, None)
                assert (
                    connection.execute(
                        text("SELECT job_id, build_id, created_at FROM submission_finalization_results")
                    ).one()
                    == original
                )
    finally:
        engine.dispose()


def test_finalization_input_migration_backfills_and_rejects_updates(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Existing job inputs survive the split and the retained copy cannot be edited."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{IMMUTABLE_FINALIZATION_INPUT_REVISION}-1")
    engine = create_engine(migration_database_url)
    draft_id = "44444444-4444-4444-8444-444444444444"
    job_id = "55555555-5555-4555-8555-555555555555"
    payload: dict[str, object] = {"payload_schema": 2, "target": "door"}
    payload_sha256 = submission_payload_digest(payload)
    try:
        with engine.begin() as connection:
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO submission_drafts ("
                    "id, owner_account_id, schema_id, schema_revision, category, answers, origin, expires_at"
                    ") VALUES ("
                    ":draft_id, :account_id, 'test', 1, 'door', '{}'::jsonb, 'web', now() + interval '1 day'"
                    ")"
                ),
                {"draft_id": draft_id, "account_id": account_id},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_jobs ("
                    "id, draft_id, draft_revision, payload, payload_sha256, status, attention_issues"
                    ") VALUES ("
                    ":job_id, :draft_id, 0, CAST(:payload AS jsonb), :payload_sha256, 'pending', '[]'::jsonb"
                    ")"
                ),
                {
                    "job_id": job_id,
                    "draft_id": draft_id,
                    "payload": json.dumps(payload),
                    "payload_sha256": payload_sha256,
                },
            )

        command.upgrade(config, IMMUTABLE_FINALIZATION_INPUT_REVISION)
        with engine.connect() as connection:
            retained = connection.execute(
                text("SELECT payload, payload_sha256 FROM submission_finalization_inputs WHERE job_id = :job_id"),
                {"job_id": job_id},
            ).one()
            assert retained.payload == payload
            assert retained.payload_sha256 == payload_sha256

        with (
            pytest.raises(DBAPIError, match="submission finalization inputs are immutable"),
            engine.begin() as connection,
        ):
            connection.execute(
                text(
                    "UPDATE submission_finalization_inputs "
                    "SET payload = '{\"payload_schema\": 3}'::jsonb WHERE job_id = :job_id"
                ),
                {"job_id": job_id},
            )

        command.downgrade(config, f"{IMMUTABLE_FINALIZATION_INPUT_REVISION}-1")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT payload FROM submission_finalization_jobs WHERE id = :job_id"),
                    {"job_id": job_id},
                ).scalar_one()
                == payload
            )
            assert (
                connection.execute(text("SELECT to_regclass('public.submission_finalization_inputs')")).scalar_one()
                is None
            )
    finally:
        engine.dispose()


def test_sponsor_migration_refuses_to_discard_retained_provenance(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sponsor downgrade is allowed only after every new provenance field is empty."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    # This historical fixture uses retired schema 3, before the payload reset.
    command.upgrade(config, "a7c1e5b9d304")
    engine = create_engine(migration_database_url)
    installation_id = "77777777-7777-4777-8777-777777777777"
    draft_id = "88888888-8888-4888-8888-888888888888"
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            build_id = connection.execute(
                text(
                    "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated, "
                    "sponsor_installation_id, sponsor_display_name) "
                    "VALUES (0, 'Utility', :account_id, false, :installation_id, 'Example server') RETURNING id"
                ),
                {"account_id": account_id, "installation_id": installation_id},
            ).scalar_one()
            connection.execute(text("INSERT INTO utilities (build_id) VALUES (:id)"), {"id": build_id})

        with pytest.raises(DBAPIError, match="cannot downgrade while sponsor attribution schema data is retained"):
            command.downgrade(config, "f4a5b6c7d8e9")

        with engine.begin() as connection:
            _begin_build_edit(connection)
            connection.execute(
                text("UPDATE builds SET sponsor_installation_id = NULL, sponsor_display_name = NULL WHERE id = :id"),
                {"id": build_id},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_drafts (id, owner_account_id, schema_id, schema_revision, category, "
                    "answers, origin, source_installation_id, expires_at) VALUES "
                    "(:draft_id, :account_id, 'test', 1, 'utility', '{}'::jsonb, 'paper', :installation_id, "
                    "now() + interval '1 day')"
                ),
                {"draft_id": draft_id, "account_id": account_id, "installation_id": installation_id},
            )

        with pytest.raises(DBAPIError, match="cannot downgrade while sponsor attribution schema data is retained"):
            command.downgrade(config, "f4a5b6c7d8e9")

        with engine.begin() as connection:
            connection.execute(
                text("UPDATE submission_drafts SET source_installation_id = NULL WHERE id = :id"),
                {"id": draft_id},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_jobs ("
                    "id, draft_id, draft_revision, payload, status, attention_at, attention_issues"
                    ") VALUES ("
                    "'99999999-9999-4999-8999-999999999999', :draft_id, 0, "
                    "'{\"payload_schema\": 3}'::jsonb, 'needs_attention', now(), "
                    '\'[{"field_id": "submission", "reason": "target_rejected"}]\'::jsonb'
                    ")"
                ),
                {"draft_id": draft_id},
            )

        with pytest.raises(DBAPIError, match="cannot downgrade while sponsor attribution schema data is retained"):
            command.downgrade(config, "f4a5b6c7d8e9")

        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM submission_finalization_jobs WHERE draft_id = :draft_id"),
                {"draft_id": draft_id},
            )
        command.downgrade(config, "f4a5b6c7d8e9")
    finally:
        engine.dispose()


def test_sponsor_migration_refuses_unresolved_legacy_attribution(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Schema-two requests cannot cross the migration without a verified sponsor snapshot."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "f4a5b6c7d8e9")
    engine = create_engine(migration_database_url)
    draft_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    try:
        with engine.begin() as connection:
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO submission_drafts (id, owner_account_id, schema_id, schema_revision, category, "
                    "answers, origin, expires_at) VALUES ("
                    ":draft_id, :account_id, 'test', 1, 'utility', '{}'::jsonb, 'paper', now() + interval '1 day')"
                ),
                {"draft_id": draft_id, "account_id": account_id},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_jobs ("
                    "id, draft_id, draft_revision, payload, status, attention_at, attention_issues"
                    ") VALUES ("
                    "'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', :draft_id, 0, "
                    '\'{"payload_schema": 2, "sponsor_attribution": true}\'::jsonb, '
                    "'needs_attention', now(), "
                    '\'[{"field_id": "sponsor_attribution", "reason": "target_rejected"}]\'::jsonb'
                    ")"
                ),
                {"draft_id": draft_id},
            )

        with pytest.raises(DBAPIError, match="cannot migrate unresolved legacy sponsor attribution requests"):
            command.upgrade(config, "head")

        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM submission_finalization_jobs WHERE draft_id = :draft_id"), {"draft_id": draft_id}
            )
        # The check lasted until submission payloads took a spec, which reused schema 2.
        command.upgrade(config, f"{SUBMISSION_SPEC_PAYLOAD_REVISION}-1")

        with (
            pytest.raises(DBAPIError, match="submission_finalization_jobs_legacy_sponsor_forbidden"),
            engine.begin() as connection,
        ):
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_jobs ("
                    "id, draft_id, draft_revision, payload, status, attention_at, attention_issues"
                    ") VALUES ("
                    "'cccccccc-cccc-4ccc-8ccc-cccccccccccc', :draft_id, 0, "
                    '\'{"payload_schema": "2", "sponsor_attribution": "true"}\'::jsonb, '
                    "'needs_attention', now(), "
                    '\'[{"field_id": "sponsor_attribution", "reason": "target_rejected"}]\'::jsonb'
                    ")"
                ),
                {"draft_id": draft_id},
            )
    finally:
        engine.dispose()


def test_alembic_detects_managed_function_and_trigger_drift(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changed functions and missing triggers are surfaced by Alembic autogenerate."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "head")

    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    CREATE OR REPLACE FUNCTION public.enqueue_build_change()
                    RETURNS trigger
                    LANGUAGE plpgsql
                    AS $$
                    BEGIN
                        RETURN NEW;
                    END;
                    $$
                    """
                )
            )
            connection.execute(text("DROP TRIGGER builds_enqueue_build_change ON public.builds"))
    finally:
        engine.dispose()

    with pytest.raises(CommandError, match="New upgrade operations detected"):
        command.check(config)


def test_idempotency_encryption_migration_purges_plaintext_replay_rows(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy response bodies cannot survive into the ciphertext-only schema."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "d2f3a4b5c6d7")

    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO idempotency_requests ("
                    "id, principal, idempotency_key, request_fingerprint, method, route, state, "
                    "response_status, response_headers, response_body, completed_at, expires_at"
                    ") VALUES ("
                    "'11111111-1111-1111-1111-111111111111', 'account:1', 'legacy-secret', "
                    "decode('00', 'hex'), 'POST', '/v1/minecraft/installations', 'completed', 201, "
                    "'{\"content-type\":\"application/json\"}'::jsonb, 'plaintext-secret', now(), "
                    "now() + interval '24 hours'"
                    ")"
                )
            )
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM idempotency_requests")).scalar_one() == 0
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'idempotency_requests'"
                    )
                ).scalars()
            )
    finally:
        engine.dispose()

    assert "response_body" not in columns
    assert {"response_body_ciphertext", "response_body_key_id", "response_body_nonce"} <= columns


def test_legacy_tag_cutover_refuses_unimported_legacy_rows(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The legacy tag migration fails before dropping unmatched legacy data."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "b8c9d0e1f2a3")

    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO restrictions (build_category, name, type) "
                    "VALUES ('Door', 'Migration parity sentinel', 'miscellaneous')"
                )
            )
    finally:
        engine.dispose()

    with pytest.raises(DBAPIError, match="restriction definitions are not fully imported"):
        command.upgrade(config, "head")


def test_submission_content_policy_migration_preserves_uploads_and_retry_identity(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Existing drafts and queued payloads survive removal of content filtering."""
    import hashlib
    import json
    from uuid import uuid4

    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "a3c5e7f9b1d2")
    draft_id, job_id, artifact_id = uuid4(), uuid4(), uuid4()
    payload = {
        "payload_schema": 1,
        "schema_id": "build_submission.v1",
        "schema_revision": 1,
        "schematic_policy": {
            "visibility": "public_download",
            "license": "cc_by_4_0",
            "rights_attested": True,
            "include_inventories": False,
            "include_free_text": False,
        },
        "artifacts": {"sanitized_schematic_id": str(artifact_id), "normalized_media_upload_ids": []},
    }
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO submission_drafts "
                    "(id, owner_account_id, schema_id, schema_revision, category, revision, status, answers, "
                    "origin, expires_at) VALUES (:id, :owner, 'build_submission.v1', 1, 'other', 7, 'processing', "
                    "CAST(:answers AS jsonb), 'web', now() + interval '7 days')"
                ),
                {
                    "id": draft_id,
                    "owner": account_id,
                    "answers": json.dumps({"display_name": "Door", "include_inventories": False}),
                },
            )
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_jobs "
                    "(id, draft_id, draft_revision, payload, payload_sha256, status, attention_issues) "
                    "VALUES (:id, :draft, 7, CAST(:payload AS jsonb), :digest, 'pending', '[]'::jsonb)"
                ),
                {"id": job_id, "draft": draft_id, "payload": json.dumps(payload), "digest": "a" * 64},
            )
        command.upgrade(config, "b4d6f8a0c2e4")
        with engine.connect() as connection:
            draft = connection.execute(
                text("SELECT schema_revision, revision, answers FROM submission_drafts WHERE id = :id"),
                {"id": draft_id},
            ).one()
            job = connection.execute(
                text("SELECT draft_revision, payload, payload_sha256 FROM submission_finalization_jobs WHERE id = :id"),
                {"id": job_id},
            ).one()
        assert draft == (2, 8, {"display_name": "Door"})
        assert job.draft_revision == draft.revision
        assert job.payload["schema_revision"] == 2
        assert job.payload["payload_schema"] == 2
        assert job.payload["artifacts"] == {"schematic_id": str(artifact_id), "normalized_media_upload_ids": []}
        assert job.payload["schematic_policy"] == {
            "visibility": "public_download",
            "license": "cc_by_4_0",
            "rights_attested": True,
        }
        encoded = json.dumps(job.payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        assert job.payload_sha256 == hashlib.sha256(encoded).hexdigest()
    finally:
        engine.dispose()


def test_finalization_attempt_migration_preserves_history_and_refuses_lossy_downgrade(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retained jobs keep their identity and payload when the one-job bound is removed."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "b5d9f2a7c0e3")
    engine = create_engine(migration_database_url)
    draft_id = "88888888-8888-4888-8888-888888888888"
    job_id = "99999999-9999-4999-8999-999999999999"
    try:
        with engine.begin() as connection:
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO submission_drafts (id, owner_account_id, schema_id, schema_revision, category, "
                    "answers, origin, expires_at) VALUES "
                    "(:draft_id, :account_id, 'test', 1, 'other', '{}'::jsonb, 'web', now() + interval '1 day')"
                ),
                {"draft_id": draft_id, "account_id": account_id},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_jobs "
                    "(id, draft_id, draft_revision, payload, status, attention_at, attention_issues) "
                    'VALUES (:job_id, :draft_id, 0, \'{"description": "retained"}\'::jsonb, '
                    '\'needs_attention\', now(), \'[{"field_id": "schematic", '
                    '"reason": "schematic_required"}]\'::jsonb)'
                ),
                {"job_id": job_id, "draft_id": draft_id},
            )
        command.upgrade(config, "c6e0a3b8d1f4")
        with engine.begin() as connection:
            retained = connection.execute(
                text("SELECT id::text, attempt_number, payload FROM submission_finalization_jobs")
            ).one()
            assert retained == (job_id, 1, {"description": "retained"})
        command.downgrade(config, "b5d9f2a7c0e3")
        command.upgrade(config, "c6e0a3b8d1f4")
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_jobs "
                    "(id, draft_id, draft_revision, attempt_number, status, attention_at, attention_issues) "
                    "SELECT gen_random_uuid(), draft_id, draft_revision, 2, status, attention_at, attention_issues "
                    "FROM submission_finalization_jobs WHERE id = :job_id"
                ),
                {"job_id": job_id},
            )
        with pytest.raises(RuntimeError, match="Cannot downgrade while multiple finalization attempts exist"):
            command.downgrade(config, "b5d9f2a7c0e3")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM submission_finalization_jobs")) == 2
        with engine.begin() as connection:
            connection.execute(text("UPDATE submission_drafts SET status = 'needs_attention'"))
        command.upgrade(config, "d7f1b4c9e2a5")
        with engine.connect() as connection:
            issues = connection.scalar(text("SELECT preparation_issues FROM submission_drafts"))
            assert issues == [{"field_id": "schematic", "reason": "schematic_required"}]
            assert connection.scalar(text("SELECT count(*) FROM submission_finalization_jobs")) == 2
        with pytest.raises(RuntimeError, match="Cannot downgrade while draft preparation state is retained"):
            command.downgrade(config, "c6e0a3b8d1f4")
        with engine.begin() as connection:
            connection.execute(text("UPDATE submission_drafts SET preparation_issues = '[]'::jsonb"))
        command.downgrade(config, "c6e0a3b8d1f4")
    finally:
        engine.dispose()


def test_inferred_capacity_migration_preserves_provenance(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "e8a2c5d0f3b6")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO submission_drafts (id, owner_account_id, schema_id, schema_revision, category, "
                    "answers, origin, expires_at) VALUES "
                    "(gen_random_uuid(), :owner, 'test', 1, 'other', '{}'::jsonb, 'discord', now() + interval '7 days')"
                ),
                {"owner": account_id},
            )
            assert connection.scalar(text("SELECT inferred FROM submission_drafts")) is False
            connection.execute(text("UPDATE submission_drafts SET inferred = true"))
        with pytest.raises(RuntimeError, match="Cannot downgrade while inferred drafts are retained"):
            command.downgrade(config, "d7f1b4c9e2a5")
        with engine.begin() as connection:
            connection.execute(text("UPDATE submission_drafts SET inferred = false"))
        command.downgrade(config, "d7f1b4c9e2a5")
        command.upgrade(config, "e8a2c5d0f3b6")
    finally:
        engine.dispose()


def test_migration_history_records_the_chain_and_guards_edited_scripts(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The migration ledger records applied steps and rejects changed scripts.

    Reuse one database at head for the ledger checks. Corrupt stored digests to simulate
    script changes without modifying migration files in the working tree.
    """
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    # BuildConfig requires the pair, which is what the image supplies.
    monkeypatch.setenv("SQUID_BUILD_COMMIT_HASH", "0123456789abcdef")
    monkeypatch.setenv("SQUID_BUILD_COMMIT_MESSAGE", "record the migration chain")
    config = Config(toml_file="pyproject.toml")
    script_directory = ScriptDirectory.from_config(config)
    scripts = {script.revision: script for script in script_directory.walk_revisions()}
    corrupt = text(f"UPDATE {HISTORY_TABLE} SET script_sha256 = repeat('0', 64) WHERE revision = :revision")

    command.upgrade(config, "head")

    engine = create_engine(migration_database_url)
    try:
        with engine.connect() as connection:
            recorded = connection.execute(
                text(
                    "SELECT revision, direction, script_sha256, release_version, applied_at "
                    f"FROM {HISTORY_TABLE} ORDER BY id"
                )
            ).all()

        assert {row.revision for row in recorded} == set(scripts)
        assert {row.direction for row in recorded} == {"upgrade"}
        assert {row.release_version for row in recorded} == {"0123456789abcdef"}
        assert all(row.script_sha256 == script_digest(scripts[row.revision]) for row in recorded)
        # The recorded chain should contain distinct application times, not one release timestamp.
        assert len({row.applied_at for row in recorded}) > 1

        command.downgrade(config, f"{DYNAMIC_VOTING_REVISION}-1")
        with engine.connect() as connection:
            directions = connection.execute(
                text(f"SELECT direction FROM {HISTORY_TABLE} WHERE revision = :revision ORDER BY id"),
                {"revision": DYNAMIC_VOTING_REVISION},
            ).scalars()
            assert list(directions) == ["upgrade", "downgrade"]

        # A revision the database has left contributes no DDL to it, so an edit to that revision
        # is legitimate and must not block the next deploy.
        with engine.begin() as connection:
            connection.execute(corrupt, {"revision": DYNAMIC_VOTING_REVISION})
        command.upgrade(config, "head")

        # A database older than the ledger has applied revisions and no digests at all, which is
        # absence of evidence and must not be read as an edit.
        with engine.begin() as connection:
            connection.execute(text(f"TRUNCATE {HISTORY_TABLE}"))
        command.upgrade(config, "head")

        with engine.begin() as connection:
            assert set(adopt_script_digests(connection, script_directory)) == set(scripts)
        with engine.connect() as connection:
            rows = connection.execute(text(f"SELECT revision, script_sha256 FROM {HISTORY_TABLE}")).all()
        assert {row.revision: row.script_sha256 for row in rows} == {
            revision: script_digest(script) for revision, script in scripts.items()
        }

        head_revision = script_directory.get_current_head()
        assert head_revision is not None
        with engine.begin() as connection:
            connection.execute(corrupt, {"revision": head_revision})
        # A no-op upgrade still verifies, so the guard does not need a pending step to fire.
        with pytest.raises(CommandError, match="have been edited since this database ran them"):
            command.upgrade(config, "head")

        with engine.begin() as connection:
            assert set(repair_script_digests(connection, script_directory)) == {head_revision}
        with engine.connect() as connection:
            assert divergent_revisions(connection, script_directory) == {}
        command.upgrade(config, "head")
    finally:
        engine.dispose()


def test_schema_audit_constraints(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject invalid categories, aliases, and object keys at the database boundary."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    command.upgrade(Config(toml_file="pyproject.toml"), "head")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            for category in (None, "Unknown"):
                with pytest.raises(DBAPIError), connection.begin_nested():
                    connection.execute(
                        text(
                            "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated) "
                            "VALUES (0, :category, :account, false)"
                        ),
                        {"category": category, "account": account},
                    )
            with pytest.raises(DBAPIError), connection.begin_nested():
                connection.execute(
                    text(
                        "INSERT INTO schematic_files (sha256, byte_size, source_format, object_key) "
                        "VALUES (:sha, 1, 'schem', 'wrong/key')"
                    ),
                    {"sha": "a" * 64},
                )
            roles = list(
                connection.execute(
                    text(
                        "INSERT INTO permission_roles (slug, name) VALUES ('audit-aa', 'A'), ('audit-bb', 'B'), "
                        "('audit-cc', 'C') RETURNING id"
                    )
                ).scalars()
            )
            connection.execute(
                text("INSERT INTO permission_role_includes (role_id, included_role_id) VALUES (:a, :b), (:b, :c)"),
                dict(zip(("a", "b", "c"), roles, strict=True)),
            )
            with pytest.raises(DBAPIError, match="inclusion cycle"), connection.begin_nested():
                connection.execute(
                    text("INSERT INTO permission_role_includes (role_id, included_role_id) VALUES (:c, :a)"),
                    {"a": roles[0], "c": roles[2]},
                )
    finally:
        engine.dispose()


def test_schema_audit_backfills_legacy_rows(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preserve loadable builds and exact aliases while dropping unresolvable legacy votes."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "d5f9a2b7e0c3")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            accounts = [
                connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
                for _ in range(3)
            ]
            build = connection.execute(
                text(
                    "INSERT INTO builds (submission_status, submitter_account_id, ai_generated) "
                    "VALUES (0, :account, false) RETURNING id"
                ),
                {"account": accounts[0]},
            ).scalar_one()
            vote_session = connection.execute(
                text(
                    "INSERT INTO vote_sessions (status, result, author_account_id, kind, pass_threshold, fail_threshold) "
                    "VALUES ('open', 'pending', :account, 'delete_log', 3, -3) RETURNING id"
                ),
                {"account": accounts[0]},
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO delete_log_vote_sessions "
                    "(vote_session_id, target_message_id, target_channel_id, target_server_id) VALUES (:session, 1, 2, 3)"
                ),
                {"session": vote_session},
            )
            connection.execute(
                text(
                    "INSERT INTO vote_session_options (vote_session_id, guild_id, emoji, identifier, choice, position) "
                    "VALUES (:session, 0, 'yes', 'approve', 'approve', 0), "
                    "(:session, 42, 'yes', 'approve', 'approve', 0)"
                ),
                {"session": vote_session},
            )
            connection.execute(
                text(
                    "INSERT INTO votes (vote_session_id, account_id, guild_id, option_id, emoji, weight) "
                    "VALUES (:session, :local, 42, 'approve', 'yes', 1), "
                    "(:session, :global, 0, 'approve', 'yes', 1), "
                    "(:session, :missing, 42, 'missing', '?', 1)"
                ),
                {"session": vote_session, "local": accounts[0], "global": accounts[1], "missing": accounts[2]},
            )
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT category FROM builds JOIN other_builds ON builds.id = other_builds.build_id WHERE id = :id"
                    ),
                    {"id": build},
                ).scalar_one()
                == "Other"
            )
            ballots = connection.execute(
                text("SELECT account_id, guild_id, option_identifier, emoji FROM votes ORDER BY account_id")
            ).all()
            assert ballots == [(accounts[0], 42, "approve", "yes"), (accounts[1], None, "approve", "yes")]
        command.check(config)
    finally:
        engine.dispose()


def test_record_terminology_preserves_identities_and_json(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rename populated titles and filters in both directions without losing identity or unrelated JSON."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "b9d3e6f1c4a7")
    engine = create_engine(migration_database_url)
    original_filter = {
        "record_classes": ["fastest"],
        "version_scopes": ["current", "all_time"],
        "build_kinds": ["door"],
    }
    original_document = {"record_class": "fastest", "version_scope": "current", "build_kind": "door"}
    try:
        with engine.begin() as connection:
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO notification_subscriptions (account_id, kind, filter) "
                    "VALUES (:account_id, 'record_filter', CAST(:filter AS jsonb))"
                ),
                {"account_id": account_id, "filter": json.dumps(original_filter)},
            )
            title_id = connection.execute(
                text("""
                INSERT INTO record_competitions (record_class, build_kind, version_scope, category_key)
                VALUES ('fastest', 'door', 'current', :key) RETURNING public_id
            """),
                # The key must parse, since the test upgrades to head.
                {"key": "door:door|2x2|t[]|Door:r[]:p[]"},
            ).scalar_one()
            document_id = connection.execute(
                text("""
                    INSERT INTO search_documents
                        (resource_kind, source_key, title, normalized_title, fuzzy_text, source_hash, document_data, tags)
                    VALUES ('record', 'result:1', 'Fastest Door', 'fastest door', 'fastest door', 'old-hash',
                        CAST(:document AS jsonb), ARRAY['fastest', 'current']) RETURNING id
                """),
                {"document": json.dumps(original_document)},
            ).scalar_one()
            connection.execute(
                text("""
                    INSERT INTO search_document_facets (document_id, field_name, ordinal, text_value)
                    VALUES (:id, 'record_class', 0, 'fastest'), (:id, 'version_scope', 0, 'current')
                """),
                {"id": document_id},
            )

        command.upgrade(config, "c0e4f7a2d5b8")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT public_id FROM record_titles")).scalar_one() == title_id
            assert connection.execute(text("SELECT version_scope FROM record_titles")).scalar_one() == "up_to_date"
            assert connection.execute(text("SELECT filter FROM notification_subscriptions")).scalar_one() == {
                "base_titles": ["fastest"],
                "version_scopes": ["up_to_date", "all_time"],
                "build_kinds": ["door"],
            }
            assert connection.execute(text("SELECT document_data FROM search_documents")).scalar_one() == {
                "base_title": "fastest",
                "version_scope": "up_to_date",
                "build_kind": "door",
            }
            assert dict(
                connection.execute(text("SELECT field_name, text_value FROM search_document_facets")).all()
            ) == {
                "base_title": "fastest",
                "version_scope": "up_to_date",
            }
            assert connection.execute(text("SELECT tags FROM search_documents")).scalar_one() == [
                "fastest",
                "up_to_date",
            ]

        command.downgrade(config, "b9d3e6f1c4a7")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT public_id FROM record_competitions")).scalar_one() == title_id
            assert connection.execute(text("SELECT version_scope FROM record_competitions")).scalar_one() == "current"
            assert (
                connection.execute(text("SELECT filter FROM notification_subscriptions")).scalar_one()
                == original_filter
            )
            assert (
                connection.execute(text("SELECT document_data FROM search_documents")).scalar_one() == original_document
            )
            assert dict(
                connection.execute(text("SELECT field_name, text_value FROM search_document_facets")).all()
            ) == {
                "record_class": "fastest",
                "version_scope": "current",
            }
            assert connection.execute(text("SELECT tags FROM search_documents")).scalar_one() == ["fastest", "current"]
        command.upgrade(config, "head")
        command.check(config)
    finally:
        engine.dispose()


def _insert_build(connection: Connection, account_id: int) -> int:
    build_id = connection.execute(
        text(
            "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated) "
            "VALUES (0, 'Other', :account, false) RETURNING id"
        ),
        {"account": account_id},
    ).scalar_one()
    connection.execute(text("INSERT INTO other_builds (build_id) VALUES (:id)"), {"id": build_id})
    return build_id


def _insert_vote_session(connection: Connection, account_id: int, kind: str) -> int:
    # Generic polls close at their deadline, so they carry no thresholds.
    threshold = None if kind == "generic" else 1
    return connection.execute(
        text(
            "INSERT INTO vote_sessions (status, result, author_account_id, kind, pass_threshold, fail_threshold) "
            "VALUES ('open', 'pending', :author, :kind, :threshold, -CAST(:threshold AS real)) RETURNING id"
        ),
        {"author": account_id, "kind": kind, "threshold": threshold},
    ).scalar_one()


def _begin_build_edit(connection: Connection) -> None:
    connection.execute(
        text(
            "SELECT begin_build_edit(jsonb_build_object("
            "'actor_system', 'migration_test', 'source', 'test', 'operation', 'edit', "
            "'operation_id', gen_random_uuid()))"
        )
    )


def test_deleting_a_build_removes_only_its_vote_sessions(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A build delete must not take generic polls or delete-log votes with it."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    command.upgrade(Config(toml_file="pyproject.toml"), "head")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            doomed_build, kept_build = _insert_build(connection, account), _insert_build(connection, account)
            sessions = {}
            for name, build_id in (("doomed", doomed_build), ("kept_build", kept_build)):
                sessions[name] = _insert_vote_session(connection, account, "build")
                connection.execute(
                    text("INSERT INTO build_vote_sessions (vote_session_id, build_id, changes) VALUES (:s, :b, '[]')"),
                    {"s": sessions[name], "b": build_id},
                )
            sessions["generic"] = _insert_vote_session(connection, account, "generic")
            connection.execute(
                text(
                    "INSERT INTO generic_vote_sessions (vote_session_id, question, visibility, deadline) "
                    "VALUES (:s, 'Q?', 'visible_live', now() + interval '1 day')"
                ),
                {"s": sessions["generic"]},
            )
            sessions["delete_log"] = _insert_vote_session(connection, account, "delete_log")
            connection.execute(
                text(
                    "INSERT INTO delete_log_vote_sessions "
                    "(vote_session_id, target_message_id, target_channel_id, target_server_id) VALUES (:s, 1, 2, 3)"
                ),
                {"s": sessions["delete_log"]},
            )

        with engine.begin() as connection:
            _begin_build_edit(connection)
            # The old statement trigger deleted every orphan-looking session even when no build matched.
            connection.execute(text("DELETE FROM builds WHERE id = -1"))
            connection.execute(text("DELETE FROM builds WHERE id = :id"), {"id": doomed_build})

        with engine.connect() as connection:
            remaining = set(connection.execute(text("SELECT id FROM vote_sessions")).scalars())
        assert remaining == {sessions["kept_build"], sessions["generic"], sessions["delete_log"]}
    finally:
        engine.dispose()


def test_role_includes_stay_within_one_guild(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A role may include global roles and roles of its own guild, but no other guild's roles."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    command.upgrade(Config(toml_file="pyproject.toml"), "head")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            ids = dict(
                connection.execute(
                    text(
                        "INSERT INTO permission_roles (slug, name, guild_id) VALUES "
                        "('global-a', 'A', NULL), ('global-b', 'B', NULL), "
                        "('guild-one', 'One', 1), ('guild-one-b', 'One B', 1), ('guild-two', 'Two', 2) "
                        "RETURNING slug, id"
                    )
                ).all()
            )
            include = text("INSERT INTO permission_role_includes (role_id, included_role_id) VALUES (:role, :inc)")
            for role, included in (("global-a", "global-b"), ("guild-one", "global-a"), ("guild-one", "guild-one-b")):
                connection.execute(include, {"role": ids[role], "inc": ids[included]})
            for role, included in (("global-b", "guild-one"), ("guild-one", "guild-two")):
                with pytest.raises(DBAPIError, match="own guild"), connection.begin_nested():
                    connection.execute(include, {"role": ids[role], "inc": ids[included]})
    finally:
        engine.dispose()


def test_build_lease_and_embedding_writes_queue_nothing(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only a visible change to a build may queue search, recompute, or Discord work."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    command.upgrade(Config(toml_file="pyproject.toml"), "head")
    engine = create_engine(migration_database_url)
    queues = ("search_projection_queue", "record_recompute_queue", "discord_sync_queue")
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            build_id = _insert_build(connection, account)
            for queue in queues:
                connection.execute(text(f"DELETE FROM {queue}"))
            connection.execute(
                text(
                    "UPDATE builds SET locked_at = now(), lock_token = gen_random_uuid(), "
                    "lock_expires_at = now() + interval '5 minutes' WHERE id = :id"
                ),
                {"id": build_id},
            )
            connection.execute(
                text("UPDATE builds SET locked_at = NULL, lock_token = NULL, lock_expires_at = NULL WHERE id = :id"),
                {"id": build_id},
            )
            assert all(connection.execute(text(f"SELECT count(*) FROM {queue}")).scalar_one() == 0 for queue in queues)

            connection.execute(text("UPDATE builds SET description = 'Changed' WHERE id = :id"), {"id": build_id})
            assert connection.execute(text("SELECT count(*) FROM search_projection_queue")).scalar_one() > 0
            assert connection.execute(text("SELECT count(*) FROM discord_sync_queue")).scalar_one() > 0
    finally:
        engine.dispose()


def test_hardening_constraints(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject builds without their category's subtype row, duplicate versions, and duplicate valid codes."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    command.upgrade(Config(toml_file="pyproject.toml"), "head")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
        insert_build = text(
            "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated) "
            "VALUES (0, 'Door', :account, false) RETURNING id"
        )
        # The subtype check is deferred, so it fires at commit.
        for subtype in (None, "other_builds"):
            connection = engine.connect()
            try:
                _begin_build_edit(connection)
                build_id = connection.execute(insert_build, {"account": account}).scalar_one()
                if subtype is not None:
                    connection.execute(text(f"INSERT INTO {subtype} (build_id) VALUES (:id)"), {"id": build_id})
                with pytest.raises(DBAPIError, match="subtype counts"):
                    connection.commit()
            finally:
                connection.close()

        with engine.begin() as connection:
            insert_version = text("INSERT INTO versions (edition, label, sort_order) VALUES ('Java', '99.0.0', 990000)")
            connection.execute(insert_version)
            with pytest.raises(DBAPIError), connection.begin_nested():
                connection.execute(insert_version)
            for edition, major in (("Lego", 1), ("Java", -1)):
                with pytest.raises(DBAPIError), connection.begin_nested():
                    connection.execute(
                        text("INSERT INTO versions (edition, label, sort_order) VALUES (:edition, :label, 1)"),
                        {"edition": edition, "label": f"{major}.0.0"},
                    )

            insert_code = text(
                "INSERT INTO verification_codes (minecraft_uuid, code, username, valid) "
                "VALUES (gen_random_uuid(), 'same', 'Player', :valid)"
            )
            connection.execute(insert_code, {"valid": True})
            connection.execute(insert_code, {"valid": False})
            with pytest.raises(DBAPIError), connection.begin_nested():
                connection.execute(insert_code, {"valid": True})
    finally:
        engine.dispose()


def test_build_notes_move_into_description_without_requeueing_unchanged_cards(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Merge extra_info.user into description, and queue Discord work only where the review card changes."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "f3c6b9e4a1d7")
    engine = create_engine(migration_database_url)
    queues = ("search_projection_queue", "discord_sync_queue")
    candidates = [
        {"description": None, "extra_info": {"user": "inferred note", "unknown_patterns": ["Odd"]}},
        {"description": "kept", "extra_info": {}},
    ]
    try:
        with engine.begin() as connection:
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            # The note only in extra_info, the same note in both places, and two notes that disagree.
            only_user, same, conflict = (_insert_build(connection, account) for _ in range(3))
            notes = {only_user: (None, "legacy"), same: ("same", "same"), conflict: ("current", "stale")}
            for build_id, (description, user) in notes.items():
                connection.execute(
                    text(
                        "UPDATE builds SET description = :description, "
                        "extra_info = jsonb_build_object('user', CAST(:user AS text), 'server_info', '{}'::jsonb) "
                        "WHERE id = :id"
                    ),
                    {"id": build_id, "description": description, "user": user},
                )
            connection.execute(
                text(
                    "INSERT INTO submission_inference_runs (id, owner_account_id, inputs, state, expires_at, candidates) "
                    "VALUES (gen_random_uuid(), :account, '{}'::jsonb, 'completed', now() + interval '1 day', "
                    "CAST(:candidates AS jsonb))"
                ),
                {"account": account, "candidates": json.dumps(candidates)},
            )
            for queue in queues:
                connection.execute(text(f"DELETE FROM {queue}"))

        command.upgrade(config, "a7d2c5e8f1b3")
        with engine.connect() as connection:
            rows = {
                build_id: (description, extra_info)
                for build_id, description, extra_info in connection.execute(
                    text("SELECT id, description, extra_info FROM builds")
                )
            }
            assert {build_id: rows[build_id] for build_id in notes} == {
                only_user: ("legacy", {"server_info": {}}),
                same: ("same", {"server_info": {}}),
                conflict: ("current", {"server_info": {}}),
            }
            assert connection.execute(text("SELECT candidates FROM submission_inference_runs")).scalar_one() == [
                {"description": "inferred note", "extra_info": {"unknown_patterns": ["Odd"]}},
                {"description": "kept", "extra_info": {}},
            ]
            queued = {
                queue: set(
                    connection.execute(text(f"SELECT source_key FROM {queue} WHERE resource_kind = 'build'")).scalars()
                )
                for queue in queues
            }
            assert queued == {"search_projection_queue": {str(conflict)}, "discord_sync_queue": {str(conflict)}}
            disabled = connection.execute(
                text(
                    "SELECT count(*) FROM pg_trigger WHERE tgrelid = 'public.builds'::regclass "
                    "AND tgname LIKE 'builds_enqueue_%' AND tgenabled = 'D'"
                )
            ).scalar_one()
            assert disabled == 0

        command.downgrade(config, "f3c6b9e4a1d7")
        with engine.connect() as connection:
            restored = dict(connection.execute(text("SELECT id, extra_info->>'user' FROM builds")).tuples().all())
            assert {build_id: restored[build_id] for build_id in notes} == {
                only_user: "legacy",
                same: "same",
                conflict: "current",
            }
            assert connection.execute(text("SELECT candidates FROM submission_inference_runs")).scalar_one() == [
                {"description": "inferred note", "extra_info": {"user": "inferred note", "unknown_patterns": ["Odd"]}},
                {"description": "kept", "extra_info": {"user": "kept"}},
            ]
        command.upgrade(config, "head")
    finally:
        engine.dispose()


def test_starboard_message_migration_preserves_deletions_and_content(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    revision = "c9f4e7a2b5d8"
    command.upgrade(config, f"{revision}-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO server_settings (server_id) VALUES (10)"))
            connection.execute(
                text("""
                INSERT INTO messages (id, guild_id, channel_id, author_id, content, created_at, deleted_at)
                VALUES (100, 10, 20, 30, 'retained', now(), now()),
                       (101, 10, 20, 30, 'also retained', now(), NULL)
            """)
            )
            connection.execute(
                text("""
                INSERT INTO starboard_origin_messages
                    (id, guild_id, channel_id, author_id, author_is_bot, posted_at, deleted_at)
                VALUES (100, 10, 20, 30, false, now(), NULL),
                       (101, 10, 20, 30, false, now(), now()),
                       (102, 10, 20, 30, false, now(), NULL)
            """)
            )
        command.upgrade(config, revision)
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT id, content, deleted_at IS NOT NULL FROM messages ORDER BY id")
            ).all()
            assert rows == [(100, "retained", True), (101, "also retained", True), (102, None, False)]
        command.downgrade(config, f"{revision}-1")
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT id, deleted_at IS NOT NULL FROM starboard_origin_messages ORDER BY id")
            ).all() == [(100, True), (101, True), (102, False)]
        command.upgrade(config, revision)
        command.upgrade(config, "head")
        command.check(config)
    finally:
        engine.dispose()


def test_draft_schematic_migration_recovers_waiting_uploads(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "b2c7d0e5f8a1")
    draft_id, source_id = uuid4(), uuid4()
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            owner = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text("""
                INSERT INTO submission_drafts
                  (id, owner_account_id, schema_id, schema_revision, category, status, answers,
                   origin, expires_at, preparation_issues)
                VALUES (:draft, :owner, 'build_submission.v1', 2, 'other', 'needs_attention', '{}',
                        'discord', now() + interval '7 days',
                        '[{"field_id":"schematic","reason":"schematic_processing"}]')
            """),
                {"draft": draft_id, "owner": owner},
            )
            connection.execute(
                text("""
                INSERT INTO submission_schematic_sources
                  (id, owner_account_id, uploaded_by_account_id, filename, sha256, byte_size, state)
                VALUES (:source, :owner, :owner, 'original.schem', :sha, 3, 'waiting_sanitizer')
            """),
                {"source": source_id, "owner": owner, "sha": "a" * 64},
            )
            connection.execute(
                text("""
                INSERT INTO submission_draft_schematics (draft_id, source_id, is_primary)
                VALUES (:draft, :source, true)
            """),
                {"draft": draft_id, "source": source_id},
            )
        command.upgrade(config, "c9d2e5f8a1b4")
        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT state, sha256, analysis FROM submission_schematic_sources WHERE id = :id"),
                {"id": source_id},
            ).one()
            assert tuple(row) == ("pending", "a" * 64, None)
            assert connection.execute(
                text("SELECT preparation_retry_at IS NOT NULL FROM submission_drafts WHERE id = :id"), {"id": draft_id}
            ).scalar_one()
        command.downgrade(config, "b2c7d0e5f8a1")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT state FROM submission_schematic_sources WHERE id = :id"), {"id": source_id}
                ).scalar_one()
                == "waiting_sanitizer"
            )
        command.upgrade(config, "head")
    finally:
        engine.dispose()


def test_extender_timings_move_out_of_submission_provenance_without_history(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "a5b8c1d4e7f0")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            builds = {}
            for name, timing in (("submitted", {"extension": 7, "retraction": 9}), ("legacy", None)):
                builds[name] = connection.execute(
                    text(
                        "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated, "
                        "extra_info) VALUES (0, 'Extender', :account, false, CAST(:info AS jsonb)) RETURNING id"
                    ),
                    {
                        "account": account,
                        "info": json.dumps({"submission_provenance": {"timing": timing}} if timing else {}),
                    },
                ).scalar_one()
                connection.execute(text("INSERT INTO extenders (build_id) VALUES (:id)"), {"id": builds[name]})
        with engine.connect() as connection:
            history_before = connection.execute(text("SELECT count(*) FROM build_edit_history")).scalar_one()

        command.upgrade(config, "4fd493faba21")
        with engine.connect() as connection:
            timings = {
                build_id: (extension, retraction)
                for build_id, extension, retraction in connection.execute(
                    text("SELECT build_id, extension_time, retraction_time FROM extenders")
                )
            }
            assert timings == {builds["submitted"]: (7, 9), builds["legacy"]: (None, None)}
            assert connection.execute(text("SELECT count(*) FROM build_edit_history")).scalar_one() == history_before
            snapshot = connection.execute(
                text("SELECT build_history_snapshot_v1(:id)"), {"id": builds["submitted"]}
            ).scalar_one()
            assert snapshot["extenders"]["extension_time"] == 7

        command.downgrade(config, "a5b8c1d4e7f0")
        command.upgrade(config, "head")
    finally:
        engine.dispose()


def test_short_extender_directions_are_spelled_in_full(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "4fd493faba21")
    engine = create_engine(migration_database_url)
    directions = ("Up", "Down", "Upward", "Horizontal", None)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            builds = {}
            for direction in directions:
                build_id = connection.execute(
                    text(
                        "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated) "
                        "VALUES (0, 'Extender', :account, false) RETURNING id"
                    ),
                    {"account": account},
                ).scalar_one()
                connection.execute(
                    text("INSERT INTO extenders (build_id, orientation) VALUES (:id, :orientation)"),
                    {"id": build_id, "orientation": direction},
                )
                builds[build_id] = direction

        command.upgrade(config, "d23840d16219")
        with engine.connect() as connection:
            stored = dict(connection.execute(text("SELECT build_id, orientation FROM extenders")).all())
        assert [stored[build_id] for build_id in builds] == ["Upward", "Downward", "Upward", "Horizontal", None]
        command.upgrade(config, "head")
    finally:
        engine.dispose()


def test_video_thumbnail_role_migration_preserves_objects(migration_database_url: str) -> None:
    config = Config(toml_file="pyproject.toml")
    revision = ScriptDirectory.from_config(config).get_revision("a56b73f49542")
    assert revision is not None
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            # Isolate the role conversion from unrelated upload and draft prerequisites.
            connection.execute(
                text(
                    "CREATE TABLE media_artifacts (upload_id integer, role text, object_key text, "
                    "CONSTRAINT media_artifacts_upload_role_key UNIQUE (upload_id, role), "
                    "CONSTRAINT media_artifacts_role_check "
                    "CHECK (role IN ('output', 'poster', 'video_thumbnail', 'report')))"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO media_artifacts VALUES "
                    "(1, 'poster', 'media/posters/legacy'), "
                    "(2, 'video_thumbnail', 'media/posters/current'), "
                    "(1, 'output', 'media/normalized/output'), "
                    "(1, 'report', 'media/reports/report')"
                )
            )
            with Operations.context(MigrationContext.configure(connection)):
                revision.module.upgrade()
                rows = connection.execute(
                    text("SELECT upload_id, role, object_key FROM media_artifacts ORDER BY upload_id, role")
                ).all()
                assert rows == [
                    (1, "output", "media/normalized/output"),
                    (1, "report", "media/reports/report"),
                    (1, "video_thumbnail", "media/posters/legacy"),
                    (2, "video_thumbnail", "media/posters/current"),
                ]
                with pytest.raises(DBAPIError, match="media_artifacts_role_check"), connection.begin_nested():
                    connection.execute(text("INSERT INTO media_artifacts VALUES (3, 'poster', 'legacy')"))
                revision.module.downgrade()
                assert connection.execute(
                    text("SELECT role FROM media_artifacts WHERE object_key LIKE 'media/posters/%'")
                ).scalars().all() == ["poster", "poster"]
                revision.module.upgrade()
                assert (
                    connection.execute(
                        text("SELECT upload_id, role, object_key FROM media_artifacts ORDER BY upload_id, role")
                    ).all()
                    == rows
                )
    finally:
        engine.dispose()


def test_source_names_rewrite_build_metadata_and_history_without_new_revisions(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "b8e2c6f0a4d9")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            build = connection.execute(
                text(
                    "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated, extra_info) "
                    "VALUES (0, 'Other', :account, false, CAST(:info AS jsonb)) RETURNING id"
                ),
                {
                    "account": account,
                    "info": json.dumps({"submission_provenance": {"owner_account_id": account, "origin": "discord"}}),
                },
            ).scalar_one()
            connection.execute(text("INSERT INTO other_builds (build_id) VALUES (:id)"), {"id": build})
        with engine.connect() as connection:
            revision = connection.execute(
                text("SELECT revision FROM builds WHERE id = :id"), {"id": build}
            ).scalar_one()
            history = connection.execute(text("SELECT count(*) FROM build_edit_history")).scalar_one()
        command.upgrade(config, "c9f3a7e1b5d0")
        with engine.connect() as connection:
            metadata, retained_revision = connection.execute(
                text("SELECT extra_info, revision FROM builds WHERE id = :id"), {"id": build}
            ).one()
            assert metadata == {"source_submission": {"owner_account_id": account, "origin": "discord"}}
            assert retained_revision == revision
            assert connection.execute(text("SELECT count(*) FROM build_edit_history")).scalar_one() == history
            snapshots = (
                connection.execute(
                    text("SELECT snapshot FROM build_history_states WHERE build_id = :id"), {"id": build}
                )
                .scalars()
                .all()
            )
            assert snapshots
            assert all("submission_provenance" not in value["build"]["extra_info"] for value in snapshots)
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns WHERE table_name = 'build_tag_assignments'"
                    )
                ).scalars()
            )
            assert "origin" in columns
            assert "provenance" not in columns
        command.downgrade(config, "b8e2c6f0a4d9")
        with engine.connect() as connection:
            metadata, retained_revision = connection.execute(
                text("SELECT extra_info, revision FROM builds WHERE id = :id"), {"id": build}
            ).one()
            assert metadata == {"submission_provenance": {"owner_account_id": account, "origin": "discord"}}
            assert retained_revision == revision
            assert connection.execute(text("SELECT count(*) FROM build_edit_history")).scalar_one() == history
        command.upgrade(config, "head")
    finally:
        engine.dispose()


@pytest.mark.parametrize("conflicting_digest", [False, True])
def test_payload_schema_reset_preserves_input_immutability(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    conflicting_digest: bool,
) -> None:
    """Payload rewrites restore the input guard on upgrade, downgrade, and rollback."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    parent = "a7c1e5b9d304"
    revision = "b8e2c6f0a4d9"
    command.upgrade(config, parent)
    engine = create_engine(migration_database_url)
    draft_id, job_id = uuid4(), uuid4()
    payload = {"payload_schema": 7, "creators": ["Builder"], "taxonomy": {}, "details": {"kind": "door"}}
    digest = submission_payload_digest(payload)
    try:
        with engine.begin() as connection:
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO submission_drafts "
                    "(id, owner_account_id, schema_id, schema_revision, category, answers, origin, expires_at) "
                    "VALUES (:draft, :account, 'test', 1, 'door', '{}', 'web', now() + interval '1 day')"
                ),
                {"draft": draft_id, "account": account},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_jobs "
                    "(id, draft_id, draft_revision, payload, payload_sha256, status, attention_issues) "
                    "VALUES (:job, :draft, 0, CAST(:payload AS jsonb), :digest, 'pending', '[]')"
                ),
                {"job": job_id, "draft": draft_id, "payload": json.dumps(payload), "digest": digest},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_finalization_inputs (job_id, payload, payload_sha256) "
                    "VALUES (:job, CAST(:payload AS jsonb), :digest)"
                ),
                {"job": job_id, "payload": json.dumps(payload), "digest": "0" * 64 if conflicting_digest else digest},
            )

        if conflicting_digest:
            with pytest.raises(RuntimeError, match="conflicting digest"):
                command.upgrade(config, revision)
            with engine.connect() as connection:
                assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == parent
                for table in ("submission_finalization_jobs", "submission_finalization_inputs"):
                    assert connection.execute(text(f"SELECT payload FROM {table}")).scalar_one() == payload
                assert (
                    connection.execute(text("SELECT payload_sha256 FROM submission_finalization_jobs")).scalar_one()
                    == digest
                )
            with (
                pytest.raises(DBAPIError, match="submission finalization inputs are immutable"),
                engine.begin() as connection,
            ):
                connection.execute(text("UPDATE submission_finalization_inputs SET payload = payload"))
        else:
            for target, schema in [(revision, 1), (parent, 7), (revision, 1)]:
                if target == parent:
                    command.downgrade(config, target)
                else:
                    command.upgrade(config, target)
                with engine.connect() as connection:
                    job = connection.execute(
                        text("SELECT payload, payload_sha256 FROM submission_finalization_jobs")
                    ).one()
                    retained = connection.execute(
                        text("SELECT payload, payload_sha256 FROM submission_finalization_inputs")
                    ).one()
                    assert job == retained
                    assert retained.payload["payload_schema"] == schema
                    assert retained.payload["credits"][0]["name"] == "Builder"
                    assert retained.payload_sha256 == submission_payload_digest(retained.payload)
                with (
                    pytest.raises(DBAPIError, match="submission finalization inputs are immutable"),
                    engine.begin() as connection,
                ):
                    connection.execute(text("UPDATE submission_finalization_inputs SET payload = payload"))
    finally:
        engine.dispose()


def test_build_review_status_migration_updates_indexed_documents_and_filters(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    parent = "d6b8f4310ae2"
    revision = "5fa81c27d6b4"
    command.upgrade(config, parent)
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                WITH documents AS (
                    INSERT INTO search_documents
                        (resource_kind, source_key, title, status, normalized_title, fuzzy_text, source_hash)
                    VALUES
                        ('build', '1', 'door', 'confirmed', 'door', 'door', 'test'),
                        ('build', '2', 'Denied: door', 'denied', 'door', 'door', 'test'),
                        ('record', 'result:1', 'smallest door', 'resolved', 'door', 'door', 'test')
                    RETURNING id, status
                )
                INSERT INTO search_document_facets (document_id, field_name, text_value)
                SELECT id, 'status', status FROM documents
                """)
            )
        statuses = text("""
            SELECT document.status, facet.text_value
            FROM search_documents AS document
            JOIN search_document_facets AS facet ON facet.document_id = document.id
            ORDER BY document.source_key
            """)
        command.upgrade(config, revision)
        with engine.connect() as connection:
            assert connection.execute(statuses).all() == [
                ("approved", "approved"),
                ("rejected", "rejected"),
                ("resolved", "resolved"),
            ]
            assert connection.execute(text("SELECT source_key FROM search_projection_queue")).scalar_one() == "2"

        command.downgrade(config, parent)
        with engine.connect() as connection:
            assert connection.execute(statuses).all() == [
                ("confirmed", "confirmed"),
                ("denied", "denied"),
                ("resolved", "resolved"),
            ]
    finally:
        engine.dispose()


def test_tag_slug_backfill_prefers_query_names(migration_database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "5fa81c27d6b4")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO tag_definitions (stable_key, display_name, normalized_name, authority, semantic_kind,
                                             value_type, moderation_status, render_template, default_display_order, query_name)
                VALUES ('fallback', 'Slug test', 'slug test', 'user', 'showcase', 'none', 'approved', '{name}', 0, NULL),
                       ('named', 'Another name', 'another name', 'user', 'showcase', 'none', 'approved', '{name}', 0, 'slug_test')
            """)
            )
        command.upgrade(config, "812a54bc3f09")
        with engine.connect() as connection:
            rows = dict(connection.execute(text("SELECT stable_key, slug FROM tag_definitions")).tuples().all())
            assert rows["named"] == "slug-test"
            assert rows["fallback"].startswith("slug-test-")
        command.downgrade(config, "5fa81c27d6b4")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT to_regclass('public.tag_slugs')")) is None
    finally:
        engine.dispose()


def test_tag_and_filter_storage_rename_preserves_rows_and_trigger(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    parent = "b9e5d016c4a2"
    command.upgrade(config, parent)
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                WITH document AS (
                    INSERT INTO search_documents
                        (resource_kind, source_key, title, normalized_title, fuzzy_text, source_hash)
                    VALUES ('build', '1', 'Door', 'door', 'door', 'test')
                    RETURNING id
                )
                INSERT INTO search_document_facets (document_id, field_name, numeric_value)
                SELECT id, 'width', 3 FROM document
            """)
            )
            connection.execute(text("DELETE FROM record_recompute_queue"))
            connection.execute(text("UPDATE tag_definitions SET id = id WHERE false"))

        command.upgrade(config, "f4b7c28a610d")
        with engine.begin() as connection:
            assert connection.execute(text("SELECT numeric_value FROM search_document_filters")).scalar_one() == 3
            assert connection.execute(
                text("SELECT reasons FROM record_recompute_queue WHERE scope_key = 'door'")
            ).scalar_one() == ["tag_change"]
            connection.execute(text("DELETE FROM record_recompute_queue"))
            connection.execute(text("UPDATE tag_units SET key = key WHERE false"))
            assert connection.execute(
                text("SELECT reasons FROM record_recompute_queue WHERE scope_key = 'door'")
            ).scalar_one() == ["tag_change"]

        command.downgrade(config, parent)
        with engine.connect() as connection:
            assert connection.execute(text("SELECT numeric_value FROM search_document_facets")).scalar_one() == 3
    finally:
        engine.dispose()


def test_server_directions_move_out_of_extra_info_without_history(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    parent = "f4b7c28a610d"
    command.upgrade(config, parent)
    engine = create_engine(migration_database_url)
    infos = {
        "full": {"server_info": {"server_ip": "play.example", "coordinates": "1 2 3", "command_to_build": "/warp"}},
        "blank": {"server_info": {"server_ip": "", "coordinates": "4 5 6"}, "unknown_patterns": ["Spiral"]},
        "none": {"unknown_patterns": ["Spiral"]},
    }
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            builds = {
                name: connection.execute(
                    text(
                        "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated, "
                        "extra_info) VALUES (0, 'Other', :account, false, CAST(:info AS jsonb)) RETURNING id"
                    ),
                    {"account": account, "info": json.dumps(info)},
                ).scalar_one()
                for name, info in infos.items()
            }
            for build_id in builds.values():
                connection.execute(text("INSERT INTO other_builds (build_id) VALUES (:id)"), {"id": build_id})
        with engine.connect() as connection:
            history_before = connection.execute(text("SELECT count(*) FROM build_edit_history")).scalar_one()

        command.upgrade(config, "3c8e1f5a9d27")
        with engine.connect() as connection:
            rows = {
                row.id: (row.server_address, row.server_coordinates, row.server_command, row.extra_info)
                for row in connection.execute(
                    text("SELECT id, server_address, server_coordinates, server_command, extra_info FROM builds")
                )
            }
            assert rows == {
                builds["full"]: ("play.example", "1 2 3", "/warp", {}),
                builds["blank"]: (None, "4 5 6", None, {"unknown_patterns": ["Spiral"]}),
                builds["none"]: (None, None, None, {"unknown_patterns": ["Spiral"]}),
            }
            assert connection.execute(text("SELECT count(*) FROM build_edit_history")).scalar_one() == history_before
            snapshot = connection.execute(
                text("SELECT build_history_snapshot_v1(:id)"), {"id": builds["full"]}
            ).scalar_one()
            assert snapshot["build"]["server_command"] == "/warp"

        command.downgrade(config, parent)
        with engine.connect() as connection:
            restored = connection.execute(
                text("SELECT extra_info FROM builds WHERE id = :id"), {"id": builds["full"]}
            ).scalar_one()
            assert restored == infos["full"]
        command.upgrade(config, "head")
    finally:
        engine.dispose()


def test_public_account_id_migration_renames_columns_and_stored_keys(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    revision = "a82c82d78b61"
    command.upgrade(config, f"{revision}-1")
    engine = create_engine(migration_database_url)
    public_id = str(uuid4())
    try:
        with engine.begin() as connection:
            document_id = connection.execute(
                text(
                    "INSERT INTO search_documents (resource_kind, source_key, title, normalized_title, heading_terms, "
                    "search_vector, document_data, source_hash, embedding_hash) VALUES ('build', '1', 'Door', 'door', "
                    "'{}', ''::tsvector, CAST(:data AS jsonb), 'h', 'e') RETURNING id"
                ),
                {"data": json.dumps({"creator_ids": [public_id], "kept": 1})},
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO search_values (document_id, field_name, ordinal, text_value, normalized_text, "
                    "term_vector) VALUES (:id, 'creator_id', 0, :value, :value, ''::tsvector)"
                ),
                {"id": document_id, "value": public_id},
            )

        command.upgrade(config, revision)
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT document_data FROM search_documents WHERE id = :id"), {"id": document_id}
            ).scalar_one() == {"account_ids": [public_id], "kept": 1}
            assert (
                connection.execute(
                    text("SELECT field_name FROM search_values WHERE document_id = :id"), {"id": document_id}
                ).scalar_one()
                == "account_id"
            )
            assert connection.execute(text("SELECT to_regclass('public.public_account_redirects')")).scalar_one()
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_name = 'accounts' AND column_name = 'public_account_id'"
                    )
                ).scalar_one()
                == 1
            )

        command.downgrade(config, f"{revision}-1")
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT document_data FROM search_documents WHERE id = :id"), {"id": document_id}
            ).scalar_one() == {"creator_ids": [public_id], "kept": 1}
            assert connection.execute(text("SELECT to_regclass('public.public_creator_redirects')")).scalar_one()
    finally:
        engine.dispose()


def test_credit_attribution_migrates_historical_owners_as_automatic(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "b67a02f1de93")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            owner, other = [
                connection.scalar(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")) for _ in range(2)
            ]
            connection.execute(
                text("INSERT INTO account_identities(account_id,provider,subject) VALUES (:id,'discord','123')"),
                {"id": other},
            )
            alias = connection.scalar(
                text(
                    "INSERT INTO creator_aliases(name,normalized_name,account_id,claimed_at,claim_method) VALUES ('RedFox','redfox',:id,now(),'staff_approved') RETURNING id"
                ),
                {"id": owner},
            )
            build = connection.scalar(
                text(
                    "INSERT INTO builds(submission_status,category,submitter_account_id,ai_generated) VALUES (1,'Other',:id,false) RETURNING id"
                ),
                {"id": owner},
            )
            connection.execute(text("INSERT INTO other_builds(build_id) VALUES (:id)"), {"id": build})
            connection.execute(
                text("""INSERT INTO build_credits(build_id,position,name,kind,subject,role,attribution,alias_id) VALUES
                (:build,0,'RedFox','name',NULL,'creator','legacy',:alias),
                (:build,1,'RedFox','discord','123','designer','legacy',:alias),
                (:build,2,'OtherName','name',NULL,'layout','legacy',NULL)"""),
                {"build": build, "alias": alias},
            )
            connection.execute(
                text("INSERT INTO creator_alias_claims(alias_id,account_id,status) VALUES (:alias,:id,'pending')"),
                {"alias": alias, "id": other},
            )
        command.upgrade(config, "c6a923d9bc70")
        with engine.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT account_id,account_source,alias_id IS NOT NULL FROM build_credits WHERE build_id=:id ORDER BY position"
                ),
                {"id": build},
            ).all() == [(owner, "automatic", True), (None, "conflict", True), (None, "automatic", True)]
            assert (
                connection.scalar(
                    text("SELECT selected_credits FROM creator_alias_claims WHERE alias_id=:alias"), {"alias": alias}
                )
                == {}
            )
    finally:
        engine.dispose()


def test_discord_submission_dates_refresh_sourced_builds(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "97cd2af345e8-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            sourced = _insert_build(connection, account)
            unsourced = _insert_build(connection, account)
            original_date = connection.scalar(
                text("SELECT submission_time FROM builds WHERE id = :id"), {"id": unsourced}
            )
            connection.execute(text("INSERT INTO messages (id, author_id) VALUES (4194305, 1), (100, 1)"))
            connection.execute(
                text(
                    "INSERT INTO build_source_messages (build_id, message_id, position) VALUES (:id, 4194305, 0), (:id, 100, 1)"
                ),
                {"id": sourced},
            )
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM search_projection_queue"))
        command.upgrade(config, "97cd2af345e8")
        with engine.connect() as connection:
            assert connection.scalar(
                text("SELECT submission_time = timestamptz '2015-01-01 00:00:00.001+00' FROM builds WHERE id = :id"),
                {"id": sourced},
            )
            assert (
                connection.scalar(text("SELECT submission_time FROM builds WHERE id = :id"), {"id": unsourced})
                == original_date
            )
            assert connection.execute(
                text(
                    "SELECT source_key FROM search_projection_queue WHERE resource_kind = 'build' AND action = 'upsert'"
                )
            ).scalars().all() == [str(sourced)]
    finally:
        engine.dispose()


def test_catalogue_name_upgrade_preserves_formal_and_inline_wording(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "a71f420e8c6b")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            definition_id = connection.scalar(
                text("""
                WITH revision AS (
                    INSERT INTO rules_revisions (document_hash, calculator_version, formatter_version)
                    VALUES ('catalogue-test', '1', '2') RETURNING id
                ), record AS (
                    INSERT INTO record_titles (base_title, build_kind, version_scope, category_key)
                    VALUES ('fastest_smallest', 'door', 'all_time', 'catalogue-test') RETURNING public_id
                )
                INSERT INTO title_definitions (title_id, rules_revision_id, title, subtitle, materialization_source)
                SELECT record.public_id, revision.id, 'Fastest Smallest 2x2 Door', 'No Test Components Directional', 'eager'
                FROM revision, record RETURNING id
            """)
            )
            connection.execute(
                text("""
                WITH tag AS (
                    INSERT INTO tag_definitions (
                        stable_key, display_name, normalized_name, authority, semantic_kind, restriction_type,
                        value_type, render_template, default_display_order, moderation_status
                    ) VALUES (
                        'catalogue_test_component', 'No Test Components', 'no test components', 'official',
                        'restriction', 'component', 'none', '{name}', 0, 'approved'
                    ) RETURNING id
                )
                INSERT INTO title_definition_tags (definition_id, tag_role, tag_id)
                SELECT :definition_id, 'restriction', tag.id FROM tag
            """),
                {"definition_id": definition_id},
            )
        command.upgrade(config, "49ea36b7c112")
        with engine.connect() as connection:
            assert connection.execute(
                text("""
                SELECT title, subtitle, inline_name FROM title_definitions WHERE id = :id
            """),
                {"id": definition_id},
            ).one() == (
                "Fastest Smallest 2x2 Door",
                "No Test Components Directional",
                "Fastest Smallest No Test Components 2x2 Door (Directional)",
            )
    finally:
        engine.dispose()


def test_record_numbering_rewrites_every_stored_record_id(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Numbering records moves their foreign keys and the IDs copied into keys and payloads, both ways."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "b5d17e2c9a43-1")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            first, second = connection.execute(
                text("""
                INSERT INTO record_titles (base_title, build_kind, version_scope, category_key, created_at)
                VALUES ('fastest', 'door', 'all_time', 'a', now() - interval '1 day'),
                    ('smallest', 'door', 'all_time', 'b', now())
                RETURNING public_id
            """)
            ).scalars()
            ids = {"first": str(first), "second": str(second)}
            connection.execute(
                text("""
                INSERT INTO record_recompute_queue (scope_key, build_kind, target, title_id)
                VALUES ('door:record:' || :second, 'door', 'record', CAST(:second AS uuid))
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO search_documents
                    (resource_kind, source_key, title, normalized_title, source_hash, embedding_hash, document_data, search_vector)
                VALUES ('record', 'record:' || :first, 'Fastest', 'fastest', 'hash', 'hash',
                    jsonb_build_object('record_id', :first), to_tsvector('fastest'))
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO domain_events (event_type, aggregate_kind, aggregate_id, payload)
                VALUES ('record_run.published', 'record_run', 1, jsonb_build_object('changes', jsonb_build_array(
                    jsonb_build_object('record_id', :second, 'change', 'appeared'),
                    jsonb_build_object('record_id', 'gone', 'change', 'retired'))))
            """),
                ids,
            )
            account_id = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text("""
                INSERT INTO notification_subscriptions (account_id, kind, subject_id)
                VALUES (:account_id, 'record', CAST(:first AS uuid)), (:account_id, 'record', gen_random_uuid())
            """),
                {"account_id": account_id, **ids},
            )

        command.upgrade(config, "b5d17e2c9a43")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT id, category_key FROM record_titles ORDER BY id")).all() == [
                (1, "a"),
                (2, "b"),
            ]
            assert connection.execute(
                text("SELECT scope_key, title_id FROM record_recompute_queue WHERE target = 'record'")
            ).one() == (
                "door:record:2",
                2,
            )
            assert connection.execute(text("SELECT source_key, document_data FROM search_documents")).one() == (
                "record:1",
                {"record_id": 1},
            )
            assert connection.execute(text("SELECT payload FROM domain_events")).scalar_one() == {
                "changes": [{"record_id": 2, "change": "appeared"}, {"record_id": "gone", "change": "retired"}]
            }
            # A follow of a record that no longer exists has nothing to follow.
            assert connection.execute(
                text("SELECT kind, creator_id, record_id FROM notification_subscriptions")
            ).all() == [("record", None, 1)]
            assert (
                connection.execute(
                    text(
                        "INSERT INTO record_titles (base_title, build_kind, version_scope, category_key) "
                        "VALUES ('first', 'door', 'all_time', 'c') RETURNING id"
                    )
                ).scalar_one()
                == 3
            )
            connection.rollback()

        command.downgrade(config, "b5d17e2c9a43-1")
        with engine.connect() as connection:
            public_id = connection.execute(
                text("SELECT public_id FROM record_titles WHERE category_key = 'a'")
            ).scalar_one()
            assert connection.execute(text("SELECT source_key FROM search_documents")).scalar_one() == (
                f"record:{public_id}"
            )
            assert connection.execute(text("SELECT subject_id FROM notification_subscriptions")).scalar_one() == (
                public_id
            )
    finally:
        engine.dispose()


def test_untyped_doors_and_extenders_gain_regular_without_history(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Untyped builds must share a category with tagged Regular builds; typed ones keep theirs."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    parent = "7a3c9e2b5d41"
    command.upgrade(config, parent)
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()

            def tag(key: str, name: str, kinds: tuple[str, ...]) -> int:
                tag_id = connection.execute(
                    text("""
                    INSERT INTO tag_definitions (
                        stable_key, display_name, normalized_name, authority, semantic_kind,
                        value_type, render_template, default_display_order, moderation_status
                    ) VALUES (:key, :name, lower(:name), 'official', 'pattern', 'none', '{name}', 0, 'approved')
                    RETURNING id
                """),
                    {"key": key, "name": name},
                ).scalar_one()
                for kind in kinds:
                    connection.execute(
                        text("INSERT INTO tag_applicabilities (tag_id, build_kind) VALUES (:tag, :kind)"),
                        {"tag": tag_id, "kind": kind},
                    )
                return tag_id

            regular = tag("legacy_pattern_1", "Regular", ("Door", "Extender"))
            iris = tag("legacy_pattern_2", "Iris", ("Door",))

            def build(category: str, info: dict[str, object] | None = None, extender_type: str | None = None) -> int:
                build_id = connection.execute(
                    text(
                        "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated, "
                        "extra_info) VALUES (1, :category, :account, false, CAST(:info AS jsonb)) RETURNING id"
                    ),
                    {"category": category, "account": account, "info": json.dumps(info or {})},
                ).scalar_one()
                if category == "Extender":
                    connection.execute(
                        text("INSERT INTO extenders (build_id, extender_type) VALUES (:id, :type)"),
                        {"id": build_id, "type": extender_type},
                    )
                else:
                    connection.execute(
                        text(f"INSERT INTO {category.lower()}s (build_id) VALUES (:id)"), {"id": build_id}
                    )
                return build_id

            builds = {
                "untyped": build("Door"),
                "iris": build("Door"),
                "unresolved": build("Door", {"unknown_patterns": ["Spiral"]}),
                "extender": build("Extender", extender_type="Regular"),
                "sand": build("Extender", extender_type="Sand"),
                "entrance": build("Entrance"),
            }
            connection.execute(
                text(
                    "INSERT INTO build_tag_assignments (build_id, tag_id, value_type, origin) VALUES (:build, :tag, 'none', 'submitted')"
                ),
                {"build": builds["iris"], "tag": iris},
            )
        with engine.connect() as connection:
            history_before = connection.execute(text("SELECT count(*) FROM build_edit_history")).scalar_one()

        command.upgrade(config, "0e4f7329a169")
        with engine.connect() as connection:
            tags = connection.execute(text("SELECT build_id, tag_id FROM build_tag_assignments")).all()
            assert sorted(tags) == sorted(
                [(builds["untyped"], regular), (builds["iris"], iris), (builds["extender"], regular)]
            )
            assert connection.execute(text("SELECT count(*) FROM build_edit_history")).scalar_one() == history_before
            queued = connection.execute(text("SELECT build_id FROM record_recompute_queue")).scalars().all()
            assert {builds["untyped"], builds["extender"]} <= set(queued)

        command.downgrade(config, parent)
        with engine.connect() as connection:
            restored = connection.execute(text("SELECT build_id FROM build_tag_assignments")).scalars().all()
            assert restored == [builds["iris"]]
        command.upgrade(config, "head")
    finally:
        engine.dispose()


def test_title_rank_backfill_uses_heading_precedence(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    parent = "a75f93db24c1"
    command.upgrade(config, parent)
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO tag_definitions (stable_key, display_name, normalized_name, authority,
                    semantic_kind, value_type, render_template, default_display_order, moderation_status)
                VALUES ('legacy_pattern_151', 'Funnel', 'funnel', 'official', 'pattern', 'none', '{name}', 1, 'approved'),
                       ('legacy_pattern_152', 'Iris', 'iris', 'official', 'pattern', 'none', '{name}', 2, 'approved'),
                       ('custom_woven', 'Woven', 'woven', 'official', 'pattern', 'none', '{name}', 3, 'approved')
            """)
            )
        command.upgrade(config, "1c4a8ef236b7")
        with engine.connect() as connection:
            ranks = dict(
                connection.execute(
                    text("""
                SELECT stable_key, title_rank FROM tag_definitions
                WHERE stable_key IN ('legacy_pattern_151', 'legacy_pattern_152', 'custom_woven')
            """)
                )
                .tuples()
                .all()
            )
            assert ranks["legacy_pattern_152"] < ranks["legacy_pattern_151"]
            assert ranks["custom_woven"] is None

        command.downgrade(config, parent)
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT default_display_order FROM tag_definitions WHERE stable_key = 'custom_woven'")
                )
                == 0
            )
    finally:
        engine.dispose()


def test_category_membership_backfill_collapses_titles(migration_database_url: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "40eed131cb03")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                WITH titles AS (
                    INSERT INTO record_titles (base_title, build_kind, version_scope, category_key)
                    VALUES ('smallest', 'door', 'all_time', 'shared'), ('fastest', 'door', 'all_time', 'shared')
                    RETURNING id
                )
                INSERT INTO record_members (title_id, build_id)
                SELECT id, build_id FROM titles CROSS JOIN (VALUES (7), (3)) builds(build_id)
            """)
            )
        command.upgrade(config, "520fd4913d86")
        with engine.connect() as connection:
            assert connection.execute(
                text("""
                SELECT build_kind, version_id, category_key, build_ids FROM record_category_memberships
            """)
            ).all() == [("door", None, "shared", [3, 7])]
    finally:
        engine.dispose()


def test_door_measurements_and_history_survive_entrance_migration(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    parent = "8d3c51a079be"
    command.upgrade(config, parent)
    engine = create_engine(migration_database_url)
    snapshot = text("SELECT build_history_snapshot_v1(:id)")
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.scalar(text("INSERT INTO accounts DEFAULT VALUES RETURNING id"))
            build_id = connection.scalar(
                text(
                    "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated) "
                    "VALUES (1, 'Door', :account, false) RETURNING id"
                ),
                {"account": account},
            )
            params = {"id": build_id}
            connection.execute(
                text("""
                INSERT INTO doors (build_id, orientation, door_width, door_height, door_depth,
                    normal_opening_time, normal_closing_time, visible_opening_time, visible_closing_time)
                VALUES (:id, 'Trapdoor', 1, 2, 3, 4, 5, 6, 7)
            """),
                params,
            )
            connection.execute(
                text("""
                INSERT INTO door_timing_variants (build_id, label, opening_reset_time, closing_reset_time)
                VALUES (:id, 'default', 8, 9), (:id, 'alternate', 10, 11)
                """),
                params,
            )
            before = connection.execute(snapshot, params).scalar_one()

        command.upgrade(config, "0a6d9fc182be")
        with engine.connect() as connection:
            assert connection.execute(snapshot, params).scalar_one() == before
            assert connection.execute(text("SELECT door_width, visible_closing_time FROM entrances")).one() == (1, 7)

        command.upgrade(config, "7b6dc92e4fa1")
        with engine.connect() as connection:
            assert connection.execute(
                text("""
                SELECT opening_time, closing_time, opening_visible_time, closing_visible_time,
                       opening_reset_time, closing_reset_time
                FROM entrances WHERE build_id = :id
                """),
                params,
            ).one() == (4, 5, 6, 7, 8, 9)
            after = connection.execute(snapshot, params).scalar_one()
            assert after["doors"] == {**before["doors"], "opening_reset_time": 8, "closing_reset_time": 9}
            assert after["door_timing_variants"] == before["door_timing_variants"]

        command.downgrade(config, parent)
        with engine.connect() as connection:
            assert connection.execute(snapshot, params).scalar_one() == before
            assert connection.scalar(text("SELECT count(*) FROM entrances")) == 0
    finally:
        engine.dispose()


def test_expandable_tag_hierarchy_uses_existing_definitions(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    revision = "3f917bc84d62"
    command.upgrade(config, f"{revision}-1")

    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            identifiers = dict(
                connection.execute(
                    text("""
                        INSERT INTO tag_definitions (
                            stable_key, display_name, normalized_name, authority, semantic_kind, restriction_type,
                            value_type, render_template, moderation_status
                        )
                        SELECT key, name, lower(name), 'official', 'restriction', 'wiring-placement',
                               'none', '{name}', 'approved'
                        FROM (VALUES
                            ('expandable', 'Expandable'),
                            ('legacy_restriction_42', 'Finitely Expandable'),
                            ('infinitely_expandable', 'Infinitely Expandable')
                        ) AS tags(key, name)
                        RETURNING stable_key, id
                    """)
                ).all()
            )

        command.upgrade(config, revision)
        with engine.connect() as connection:
            relationships = set(
                connection.execute(text("SELECT source_tag_id, relation_kind, target_tag_id FROM tag_relations")).all()
            )
            assert relationships == {
                (identifiers[key], "is_a", identifiers["expandable"])
                for key in ("legacy_restriction_42", "infinitely_expandable")
            }

        command.downgrade(config, f"{revision}-1")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM tag_relations")) == 0
            assert dict(connection.execute(text("SELECT stable_key, id FROM tag_definitions")).all()) == identifiers
    finally:
        engine.dispose()


def test_timeline_titles_take_their_record_ids(migration_database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Renumber titles whose old IDs collide with other titles' new IDs, keeping their rows."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "c81f4b6d2e07")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            # Title 1 maps to record 2 and title 2 to record 1; title 3 has no record.
            connection.execute(
                text("""
                INSERT INTO record_titles (id, base_title, build_kind, version_id, category_key) OVERRIDING SYSTEM VALUE
                VALUES (1, 'smallest', 'door', NULL, 'b'), (2, 'smallest', 'door', NULL, 'a')
                """)
            )
            connection.execute(text("SELECT setval('record_titles_id_seq', 2)"))
            connection.execute(
                text("""
                INSERT INTO record_timeline_titles (id, build_kind, edition, category_key, base_title, fingerprint)
                OVERRIDING SYSTEM VALUE
                VALUES (1, 'door', 'Java', 'a', 'smallest', '\\x01'), (2, 'door', 'Java', 'b', 'smallest', '\\x02'),
                       (3, 'door', 'Java', 'c', 'smallest', '\\x03')
                """)
            )
            connection.execute(
                text("INSERT INTO record_timeline_outcomes (id, digest, payload) VALUES (1, '\\x01', '{}')")
            )
            connection.execute(
                text("""
                INSERT INTO record_timeline_current (title_id, outcome_id, releases)
                VALUES (1, 1, '{[1,2)}'), (2, 1, '{[1,2)}'), (3, 1, NULL)
                """)
            )
        command.upgrade(config, "5b7e3a90c4d1")
        with engine.connect() as connection:
            titles = dict(connection.execute(text("SELECT category_key, id FROM record_timeline_titles")).all())
            current = dict(
                connection.execute(
                    text("""
                    SELECT t.category_key, c.title_id FROM record_timeline_current c
                    JOIN record_timeline_titles t ON t.id = c.title_id
                    """)
                ).all()
            )
        assert titles["a"] == 2
        assert titles["b"] == 1
        assert titles["c"] > 2
        assert current == titles
        command.downgrade(config, "c81f4b6d2e07")
    finally:
        engine.dispose()


def test_record_follows_name_titles_and_scopes(migration_database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Map record follows to their title, pinning release-record follows to their release."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "9c3e5a1f7b24")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            older, newer = connection.execute(
                text("""
                INSERT INTO versions (edition, major_version, minor_version, patch_number)
                VALUES ('Java', 98, 0, 0), ('Java', 98, 1, 0) RETURNING id
                """)
            ).scalars()
            connection.execute(
                text(
                    "UPDATE record_version_aliases SET version_id = :newer WHERE edition = 'Java' AND name = 'up_to_date'"
                ),
                {"newer": newer},
            )
            all_time, at_older, at_newer, again = connection.execute(
                text("""
                INSERT INTO record_titles (base_title, build_kind, version_id, category_key)
                VALUES ('smallest', 'door', NULL, 'k'), ('smallest', 'door', :older, 'k'),
                       ('smallest', 'door', :newer, 'k'), ('smallest', 'door', :newer, 'k2')
                RETURNING id
                """),
                {"older": older, "newer": newer},
            ).scalars()
            connection.execute(
                text("""
                INSERT INTO notification_subscriptions (account_id, kind, record_id)
                VALUES (:account, 'record', :all_time), (:account, 'record', :at_older),
                       (:account, 'record', :at_newer), (:account, 'record', :again)
                """),
                {"account": account, "all_time": all_time, "at_older": at_older, "at_newer": at_newer, "again": again},
            )
        command.upgrade(config, "d4a8c2e61b9f")
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT record_id, record_scope, enabled FROM notification_subscriptions ORDER BY id")
            ).all()
        assert [tuple(row) for row in rows] == [
            (all_time, "all_time", True),
            (all_time, str(older), True),
            # A release follow stays on its release even while an alias targets it.
            (all_time, str(newer), True),
            # A title without an all-time record keeps its lowest record ID.
            (again, str(newer), True),
        ]
        command.downgrade(config, "9c3e5a1f7b24")
    finally:
        engine.dispose()


def test_drift_and_record_recomputes_name_titles(migration_database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point drift and recompute requests at titles, merging requests that now coincide."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "d4a8c2e61b9f")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            version = connection.execute(
                text(
                    "INSERT INTO versions (edition, major_version, minor_version, patch_number) "
                    "VALUES ('Java', 97, 0, 0) RETURNING id"
                )
            ).scalar_one()
            title, release = connection.execute(
                text("""
                INSERT INTO record_titles (base_title, build_kind, version_id, category_key)
                VALUES ('smallest', 'door', NULL, 'k'), ('smallest', 'door', :version, 'k') RETURNING id
                """),
                {"version": version},
            ).scalars()
            rules = connection.execute(
                text("""
                INSERT INTO rules_revisions (rules_source_digest, ranking_version, title_format_version)
                VALUES ('d', '1', '1') RETURNING id
                """)
            ).scalar_one()
            run = connection.execute(
                text("""
                INSERT INTO record_computation_runs (rules_revision_id, build_kind, input_generation)
                VALUES (:rules, 'door', 1) RETURNING id
                """),
                {"rules": rules},
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO record_drift (run_id, title_id, published, computed) VALUES (:run, :release, '{}', '{}')"
                ),
                {"run": run, "release": release},
            )
            connection.execute(
                text("""
                INSERT INTO record_recompute_queue (scope_key, build_kind, target, title_id)
                VALUES ('door:record:' || :release, 'door', 'record', :release),
                       ('door:record:' || :title, 'door', 'record', :title)
                """),
                {"release": release, "title": title},
            )
        command.upgrade(config, "e7b3f1a92c56")
        with engine.connect() as connection:
            drift = connection.execute(text("SELECT title_id, version_id FROM record_drift")).one()
            queued = connection.execute(
                text("SELECT scope_key, title_id FROM record_recompute_queue WHERE target = 'record'")
            ).all()
        assert tuple(drift) == (title, version)
        assert [tuple(row) for row in queued] == [(f"door:record:{title}", title)]
        command.downgrade(config, "d4a8c2e61b9f")
    finally:
        engine.dispose()


def test_title_ledger_is_archived_as_publications(migration_database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Replay the ledger into the timeline archive, one snapshot of every scope per publication time."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "e7b3f1a92c56")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            older, newer = connection.execute(
                text("""
                INSERT INTO versions (edition, major_version, minor_version, patch_number)
                VALUES ('Java', 96, 0, 0), ('Java', 96, 1, 0) RETURNING id
                """)
            ).scalars()
            all_time, at_older, at_newer = connection.execute(
                text("""
                INSERT INTO record_titles (base_title, build_kind, version_id, category_key)
                VALUES ('smallest', 'door', NULL, 'k'), ('smallest', 'door', :older, 'k'),
                       ('smallest', 'door', :newer, 'k')
                RETURNING id
                """),
                {"older": older, "newer": newer},
            ).scalars()
            rules = connection.execute(
                text("""
                INSERT INTO rules_revisions (rules_source_digest, ranking_version, title_format_version)
                VALUES ('d', '1', '1') RETURNING id
                """)
            ).scalar_one()
            run = connection.execute(
                text("""
                INSERT INTO record_computation_runs (rules_revision_id, build_kind, input_generation)
                VALUES (:rules, 'door', 1) RETURNING id
                """),
                {"rules": rules},
            ).scalar_one()
            definition = connection.execute(
                text("""
                INSERT INTO title_definitions (title_id, rules_revision_id, title, inline_name)
                VALUES (:title, :rules, 'Smallest door', 'smallest door') RETURNING id
                """),
                {"title": all_time, "rules": rules},
            ).scalar_one()
            holder = json.dumps([{"build_id": 6, "metric_snapshot": {"volume": 30}}])
            connection.execute(
                text("""
                INSERT INTO title_ledger (title_id, run_id, definition_id, published_at, retired, holders)
                VALUES (:all_time, :run, :definition, '2026-01-01Z', false, CAST(:holder AS jsonb)),
                       (:older, :run, :definition, '2026-01-01Z', false, CAST(:holder AS jsonb)),
                       (:newer, :run, :definition, '2026-01-01Z', false, CAST(:holder AS jsonb)),
                       (:older, :run, :definition, '2026-02-01Z', true, '[]')
                """),
                {
                    "all_time": all_time,
                    "older": at_older,
                    "newer": at_newer,
                    "run": run,
                    "definition": definition,
                    "holder": holder,
                },
            )
        command.upgrade(config, "f3a9c1d2e8b4")
        with engine.connect() as connection:
            title = connection.execute(text("SELECT id, edition FROM record_timeline_titles")).one()
            rows = connection.execute(
                text("""
                SELECT p.published_at::date::text, o.releases::text, x.payload
                FROM record_timeline_publications p
                JOIN record_timeline_published_outcomes o ON o.publication_id = p.id
                JOIN record_timeline_outcomes x ON x.id = o.outcome_id
                ORDER BY p.published_at, o.releases NULLS FIRST
                """)
            ).all()
        assert tuple(title) == (all_time, "Java")
        payload = {
            "holders": [{"build_id": 6, "measurements": [{"volume": 30}]}],
            "ties": [],
            "gaps": [],
            "history_complete": True,
        }
        assert [tuple(row) for row in rows] == [
            ("2026-01-01", None, payload),
            ("2026-01-01", f"{{[{older},{newer + 1})}}", payload),
            # The retirement snapshot keeps the scopes still published.
            ("2026-02-01", None, payload),
            ("2026-02-01", f"{{[{newer},{newer + 1})}}", payload),
        ]
        command.upgrade(config, "b9e5d3c7f214")
        with engine.connect() as connection:
            repairs = connection.execute(
                text("SELECT build_kind, target FROM record_recompute_queue WHERE reasons = '[\"all_time_repair\"]'")
            ).all()
            assert [tuple(row) for row in repairs] == [("door", "kind")]
        command.downgrade(config, "f3a9c1d2e8b4")
        command.downgrade(config, "e7b3f1a92c56")
    finally:
        engine.dispose()


def test_per_version_records_fold_into_titles(migration_database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep one definition per title and revision, and never reuse a dropped record ID."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "e7b3f1a92c56")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            version = connection.execute(
                text(
                    "INSERT INTO versions (edition, major_version, minor_version, patch_number) "
                    "VALUES ('Java', 95, 0, 0) RETURNING id"
                )
            ).scalar_one()
            all_time, release = connection.execute(
                text("""
                INSERT INTO record_titles (base_title, build_kind, version_id, category_key, input_generation)
                VALUES ('smallest', 'door', NULL, 'k', 4), ('smallest', 'door', :version, 'k', 7) RETURNING id
                """),
                {"version": version},
            ).scalars()
            rules = connection.execute(
                text("""
                INSERT INTO rules_revisions (rules_source_digest, ranking_version, title_format_version)
                VALUES ('d', '1', '1') RETURNING id
                """)
            ).scalar_one()
            connection.execute(
                text("""
                INSERT INTO title_definitions (title_id, rules_revision_id, title, inline_name, materialization_source)
                VALUES (:all_time, :rules, 'All time', 'all time', 'eager'),
                       (:release, :rules, 'Release', 'release', 'public_lookup')
                """),
                {"all_time": all_time, "release": release, "rules": rules},
            )
        command.upgrade(config, "a8d4e2f61c37")
        with engine.begin() as connection:
            definitions = connection.execute(
                text("SELECT title_id, title, materialization_source FROM title_definitions")
            ).all()
            title = connection.execute(text("SELECT id, input_generation FROM record_timeline_titles")).one()
            fresh = connection.execute(
                text("""
                INSERT INTO record_timeline_titles (build_kind, edition, category_key, base_title, fingerprint)
                VALUES ('door', 'Java', 'k2', 'smallest', '') RETURNING id
                """)
            ).scalar_one()
        assert [tuple(row) for row in definitions] == [(all_time, "All time", "public_lookup")]
        assert tuple(title) == (all_time, 7)
        assert fresh > release
        command.downgrade(config, "f3a9c1d2e8b4")
        with engine.connect() as connection:
            restored = connection.execute(text("SELECT id, version_id FROM record_titles ORDER BY id")).all()
        assert [tuple(row) for row in restored] == [(all_time, None), (fresh, None)]
    finally:
        engine.dispose()


def test_record_category_keys_become_rows(migration_database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Parse each category key into a row that titles, memberships and documents reference, and back."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "e2aa4fe3c7b1")
    engine = create_engine(migration_database_url)
    # Sorted by key, which numbers the new rows.
    keys = (
        "door:door|2x2x3|t[]|Skydoor:r[]:p[]:bedrock",
        "door:door|3x3|t[1,5]|Door:r[44]:p[]",
        "door:door|nx3|t[]|Trapdoor:r[44,45]:p[44:<=:3,45:at_least:1:5]",
        "extender:extender|Horizontal|None|t[Regular]:r[]:p[]",
    )
    document = {"category_key": keys[2], "kept": 1}
    try:
        with engine.begin() as connection:
            for key in keys:
                kind = key.split(":", 1)[0]
                connection.execute(
                    text("""
                    INSERT INTO record_timeline_titles (build_kind, edition, category_key, base_title, fingerprint)
                    VALUES (:kind, :edition, :key, 'smallest', '')
                    """),
                    {"kind": kind, "edition": "Bedrock" if key.endswith(":bedrock") else "Java", "key": key},
                )
                connection.execute(
                    text("""
                    INSERT INTO record_category_memberships (build_kind, version_id, category_key, build_ids)
                    VALUES (:kind, NULL, :key, ARRAY[:build]::bigint[])
                    """),
                    {"kind": kind, "key": key, "build": len(key)},
                )
            connection.execute(
                text(
                    "INSERT INTO search_documents (resource_kind, source_key, title, normalized_title, heading_terms, "
                    "search_vector, document_data, source_hash, embedding_hash) VALUES ('record', 'record:1', "
                    "'Door', 'door', '{}', ''::tsvector, CAST(:data AS jsonb), 'h', 'e')"
                ),
                {"data": json.dumps(document)},
            )

        command.upgrade(config, "b5c71e9a3d20")
        with engine.connect() as connection:
            categories = connection.execute(
                text("""
                SELECT id, build_kind, edition, door_size, door_width, door_height, door_depth, extender_length,
                       orientation, type_ids, type_names, restriction_ids, restriction_values
                FROM record_categories ORDER BY id
                """)
            ).all()
            titles = connection.execute(
                text("SELECT category_id, edition FROM record_timeline_titles ORDER BY category_id")
            ).all()
            memberships = connection.execute(
                text("SELECT category_id, build_ids FROM record_category_memberships ORDER BY category_id")
            ).all()
            upgraded = connection.execute(text("SELECT document_data FROM search_documents")).scalar_one()
        assert [tuple(row) for row in categories] == [
            (1, "door", "Bedrock", "2x2x3", 2, 2, 3, None, "Skydoor", [], [], [], []),
            (2, "door", "Java", "3x3", 3, 3, 1, None, "Door", [1, 5], [], [44], []),
            (
                3,
                "door",
                "Java",
                "nx3",
                None,
                None,
                None,
                None,
                "Trapdoor",
                [],
                [],
                [44, 45],
                [[44, "<=", "3"], [45, "at_least", "1:5"]],
            ),
            (4, "extender", "Java", None, None, None, None, None, "Horizontal", [], ["Regular"], [], []),
        ]
        assert [tuple(row) for row in titles] == [(1, "Bedrock"), (2, "Java"), (3, "Java"), (4, "Java")]
        assert [tuple(row) for row in memberships] == [(id, [len(key)]) for id, key in enumerate(keys, 1)]
        assert upgraded == {"kept": 1, "category_id": 3, "edition": "Java", "restriction_ids": [44, 45]}

        command.downgrade(config, "e2aa4fe3c7b1")
        with engine.connect() as connection:
            titles = connection.execute(
                text("SELECT category_key, edition FROM record_timeline_titles ORDER BY category_key")
            ).all()
            memberships = connection.execute(
                text("SELECT category_key, build_ids FROM record_category_memberships ORDER BY category_key")
            ).all()
            restored = connection.execute(text("SELECT document_data FROM search_documents")).scalar_one()
        assert [key for key, _ in titles] == list(keys)
        assert [tuple(row) for row in memberships] == [(key, [len(key)]) for key in keys]
        assert restored == document
    finally:
        engine.dispose()


def test_current_standings_copy_their_title_category(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fill each current row's category and criterion from its title."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "b5c71e9a3d20")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO record_categories (
                    id, build_kind, edition, orientation, type_ids, type_names, restriction_ids, restriction_values
                ) VALUES (7, 'extender', 'Java', 'Horizontal', '{}', '{}', '{}', '[]')
                """)
            )
            connection.execute(
                text("""
                INSERT INTO record_timeline_titles (id, build_kind, edition, category_id, base_title, fingerprint)
                VALUES (1, 'extender', 'Java', 7, 'fastest', '')
                """)
            )
            connection.execute(
                text("INSERT INTO record_timeline_outcomes (id, digest, payload) VALUES (1, '\\x01', '{}')")
            )
            connection.execute(text("INSERT INTO record_timeline_current (title_id, outcome_id) VALUES (1, 1)"))

        command.upgrade(config, "c3e8f1a2b4d6")
        with engine.connect() as connection:
            row = connection.execute(text("SELECT category_id, criterion FROM record_timeline_current")).one()
        assert tuple(row) == (7, "fastest")

        command.downgrade(config, "b5c71e9a3d20")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM record_timeline_current")).scalar_one() == 1
    finally:
        engine.dispose()


def test_imported_tags_take_the_keys_their_names_spell(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy keys become name keys unless taken, and "dual funnel" names the Vault tag."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{CANONICAL_TAG_KEYS_REVISION}-1")
    engine = create_engine(migration_database_url)
    insert = text(
        "INSERT INTO tag_definitions (stable_key, display_name, normalized_name, authority, semantic_kind,"
        " restriction_type, value_type, render_template, moderation_status)"
        " VALUES (:key, :name, lower(:name), 'official', :kind, :type, 'none', '{name}', 'approved') RETURNING id"
    )
    tags = {
        "legacy_restriction_1": ("Full Floor Hipster", "restriction", "wiring-placement"),
        "legacy_restriction_2": ("Semi-Floor  Hipster", "restriction", "wiring-placement"),
        "full_tileable": ("Full Tileable", "restriction", "wiring-placement"),
        "legacy_restriction_3": ("Full Tileable", "restriction", "wiring-placement"),
        "legacy_pattern_4": ("Vault", "pattern", None),
        "legacy_pattern_5": ("Vault", "pattern", None),
    }
    try:
        with engine.begin() as connection:
            ids = {
                key: connection.execute(insert, {"key": key, "name": name, "kind": kind, "type": type_}).scalar_one()
                for key, (name, kind, type_) in tags.items()
            }

        command.upgrade(config, CANONICAL_TAG_KEYS_REVISION)
        with engine.connect() as connection:
            keys = {
                row.id: row.stable_key for row in connection.execute(text("SELECT id, stable_key FROM tag_definitions"))
            }
            vault_aliases = (
                connection.execute(
                    text(
                        "SELECT a.alias FROM tag_aliases a JOIN tag_definitions d ON d.id = a.tag_id WHERE d.stable_key = 'vault'"
                    )
                )
                .scalars()
                .all()
            )

        assert keys[ids["legacy_restriction_1"]] == "full_floor_hipster"
        assert keys[ids["legacy_restriction_2"]] == "semi_floor_hipster"
        assert keys[ids["legacy_restriction_3"]] == "legacy_restriction_3"
        assert keys[ids["legacy_pattern_4"]] == "vault"
        assert keys[ids["legacy_pattern_5"]] == "legacy_pattern_5"
        assert vault_aliases == ["dual funnel"]

        command.downgrade(config, f"{CANONICAL_TAG_KEYS_REVISION}-1")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM tag_aliases")).scalar_one() == 0
    finally:
        engine.dispose()


def test_inferred_builds_become_build_specs_and_flatten_back(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stored candidates and proposals decode as specs after upgrade and keep their values on downgrade."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{BUILD_SPEC_PAYLOADS_REVISION}-1")
    engine = create_engine(migration_database_url)
    door = {
        "category": "Door",
        "width": 5,
        "height": None,
        "depth": 3,
        "patterns": ["Regular"],
        "component_restrictions": ["No Observers"],
        "extra_info": {
            "unknown_restrictions": {"wiring_placement_restrictions": ["Floating wires"]},
            "inference_review_notes": ["Check the timing"],
        },
        "creators_ign": [],
        "tags": [],
        "source_messages": [{"id": 10, "content": "A door"}],
        "door_orientation": "Skydoor",
        "door_width": 2,
        "door_height": 2,
        "door_depth": 1,
        "normal_opening_time": 20,
        "extender_orientation": None,
        "extension_length": None,
    }
    undecided_extender = {"category": None, "extension_length": 4, "source_messages": []}
    facts = {"category": "Door", "width": 9, "door_width": 4, "door_orientation": "Door", "patterns": []}
    run_id, proposal_id = uuid4(), uuid4()
    try:
        with engine.begin() as connection:
            owner = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO submission_inference_runs (id, owner_account_id, inputs, state, expires_at, candidates)"
                    " VALUES (:id, :owner, '{}'::jsonb, 'completed', now() + interval '1 day', CAST(:candidates AS jsonb))"
                ),
                {"id": run_id, "owner": owner, "candidates": json.dumps([door, undecided_extender])},
            )
            connection.execute(
                text(
                    "INSERT INTO submission_revision_proposals"
                    " (id, run_id, owner_account_id, requested_by_account_id, source_message_id, facts, before, after,"
                    " expires_at)"
                    " VALUES (:id, :run, :owner, :owner, 10, CAST(:facts AS jsonb), '{}', '{}', now() + interval '1 day')"
                ),
                {"id": proposal_id, "run": run_id, "owner": owner, "facts": json.dumps(facts)},
            )

        command.upgrade(config, BUILD_SPEC_PAYLOADS_REVISION)
        with engine.connect() as connection:
            candidates = connection.execute(text("SELECT candidates FROM submission_inference_runs")).scalar_one()
            stored_spec = connection.execute(text("SELECT spec FROM submission_revision_proposals")).scalar_one()
        inferred = [TypeAdapter(InferredSpec).validate_python(candidate) for candidate in candidates]
        assert inferred[0].spec.dimensions == (5, None, 3)
        assert inferred[0].spec.unresolved.restrictions == (("wiring_placement_restrictions", "Floating wires"),)
        assert inferred[0].spec.details == DoorSpec(
            orientation="Skydoor", door_dimensions=(2, 2, 1), normal_opening_time=20
        )
        assert inferred[0].review_notes == ("Check the timing",)
        assert inferred[0].source_messages[0].id == 10
        assert inferred[1].spec.details == ExtenderSpec(extension_length=4)
        proposal_spec = BuildSpec.from_json(stored_spec)
        assert proposal_spec.dimensions == (9, None, None)
        assert proposal_spec.details == DoorSpec(orientation="Door", door_dimensions=(4, None, None))

        command.downgrade(config, f"{BUILD_SPEC_PAYLOADS_REVISION}-1")
        with engine.connect() as connection:
            candidates = connection.execute(text("SELECT candidates FROM submission_inference_runs")).scalar_one()
            restored_facts = connection.execute(text("SELECT facts FROM submission_revision_proposals")).scalar_one()
        assert candidates[0]["door_width"] == 2
        assert candidates[0]["door_orientation"] == "Skydoor"
        assert candidates[0]["extra_info"]["inference_review_notes"] == ["Check the timing"]
        assert candidates[1]["extension_length"] == 4
        assert (restored_facts["width"], restored_facts["door_width"], restored_facts["door_orientation"]) == (
            9,
            4,
            "Door",
        )
    finally:
        engine.dispose()


def test_pending_build_edits_take_spec_names_and_return_on_downgrade(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A proposal's edit and changes move to spec names, keeping the build's other links."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{BUILD_EDIT_SPEC_NAMES_REVISION}-1")
    engine = create_engine(migration_database_url)
    patch = {
        "extra_user_info": "Faster",
        "image_urls": ["https://example.test/new.png"],
        "server_ip": "play.example",
        "creators_ign": ["Ignored"],
    }
    changes = [
        ["extra_user_info", "Slow", "Faster"],
        ["image_urls", ["https://example.test/old.png"], ["https://example.test/new.png"]],
        ["unresolved_tags", {}, {"unknown_patterns": ["Spiral"]}],
    ]
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            build_id = _insert_build(connection, account)
            connection.execute(
                text(
                    "INSERT INTO build_links (build_id, url, media_type) VALUES"
                    " (:id, 'https://example.test/old.png', 'image'), (:id, 'https://example.test/clip.mp4', 'video')"
                ),
                {"id": build_id},
            )
            session_id = _insert_vote_session(connection, account, "build_edit")
            connection.execute(
                text(
                    "INSERT INTO build_vote_sessions (vote_session_id, build_id, changes, proposal_revision, proposal_patch)"
                    " VALUES (:s, :b, CAST(:changes AS jsonb), 1, CAST(:patch AS jsonb))"
                ),
                {"s": session_id, "b": build_id, "changes": json.dumps(changes), "patch": json.dumps(patch)},
            )
            connection.execute(
                text(
                    "INSERT INTO build_submissions (build_id, submitter_account_id, edit_vote_id, base_revision, content)"
                    " VALUES (:b, :a, :s, 1, CAST(:content AS jsonb))"
                ),
                {
                    "b": build_id,
                    "a": account,
                    "s": session_id,
                    "content": json.dumps({"patch": patch, "changes": changes}),
                },
            )

        command.upgrade(config, BUILD_EDIT_SPEC_NAMES_REVISION)
        with engine.connect() as connection:
            stored_patch, stored_changes = connection.execute(
                text("SELECT proposal_patch, changes FROM build_vote_sessions")
            ).one()
            content = connection.execute(
                text("SELECT content FROM build_submissions WHERE edit_vote_id IS NOT NULL")
            ).scalar_one()
        links = [
            {"url": "https://example.test/new.png", "media_type": "image"},
            {"url": "https://example.test/clip.mp4", "media_type": "video"},
        ]
        assert stored_patch == {"description": "Faster", "server_address": "play.example", "links": links}
        assert stored_changes == [
            ["description", "Slow", "Faster"],
            ["links", [{"url": "https://example.test/old.png", "media_type": "image"}, links[1]], links],
            ["unresolved", {"restrictions": [], "patterns": []}, {"restrictions": [], "patterns": ["Spiral"]}],
        ]
        assert content == {"patch": stored_patch, "changes": stored_changes}

        command.downgrade(config, f"{BUILD_EDIT_SPEC_NAMES_REVISION}-1")
        with engine.connect() as connection:
            restored_patch, restored_changes = connection.execute(
                text("SELECT proposal_patch, changes FROM build_vote_sessions")
            ).one()
        assert restored_patch["extra_user_info"] == "Faster"
        assert restored_patch["image_urls"] == ["https://example.test/new.png"]
        assert restored_patch["video_urls"] == ["https://example.test/clip.mp4"]
        assert restored_changes == [
            ["extra_user_info", "Slow", "Faster"],
            ["image_urls", ["https://example.test/old.png"], ["https://example.test/new.png"]],
            ["unresolved_tags", {}, {"unknown_patterns": ["Spiral"]}],
        ]
    finally:
        engine.dispose()


def test_submission_receipts_carry_the_spec_and_return_on_downgrade(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A migrated finalized receipt remains readable and a trigger receipt keeps its facts."""
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, f"{SUBMISSION_SPEC_PAYLOAD_REVISION}-1")
    migration = runpy.run_path(
        "squid/core/persistence/migrations/versions/2026_12_06_0500-e7c2a9d41f36_submission_payloads_carry_specs.py"
    )
    submission = NormalizedSubmission(
        source_draft_id=uuid4(),
        owner_account_id=1,
        origin=SubmissionOrigin.DISCORD,
        schema_id="build_submission.v1",
        schema_revision=14,
        spec=BuildSpec(
            category=BuildCategory.DOOR,
            display_name="Vault",
            dimensions=(9, 8, None),
            versions=("Java 1.21.0",),
            details=DoorSpec(
                door_dimensions=(3, 3, 1), orientation="Skydoor", normal_opening_time=20, closing_reset_time=4
            ),
        ),
        tags=SubmissionTags(restriction_keys=("seamless",), pattern_keys=("regular",), pattern_proposals=("Spiral",)),
        schematic_policy=SchematicRightsPolicy(
            SubmissionSchematicVisibility.REVIEWER_ONLY, license=None, rights_attested=False
        ),
        ai_generated=False,
        sponsor_attribution=False,
        artifacts=VerifiedSubmissionArtifacts(),
    )
    finalized = migration["_restore"](encode_submission(submission))
    created = {"category": "Other", "display_name": "Imported", "capture_dimensions": {"width": 3, "height": 4}}
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
            builds = [_insert_build(connection, account) for _ in range(2)]
            for build_id, content in zip(builds, (finalized, created), strict=True):
                connection.execute(
                    text(
                        "INSERT INTO build_submissions (build_id, submitter_account_id, content)"
                        " VALUES (:b, :a, CAST(:content AS jsonb))"
                        " ON CONFLICT (build_id) WHERE edit_vote_id IS NULL DO UPDATE SET content = EXCLUDED.content"
                    ),
                    {"b": build_id, "a": account, "content": json.dumps(content)},
                )

        def receipts() -> list[dict]:
            with engine.connect() as connection:
                return [
                    connection.execute(
                        text("SELECT content FROM build_submissions WHERE build_id = :b AND edit_vote_id IS NULL"),
                        {"b": build_id},
                    ).scalar_one()
                    for build_id in builds
                ]

        command.upgrade(config, SUBMISSION_SPEC_PAYLOAD_REVISION)
        upgraded, spec_only = receipts()
        assert decode_submission(upgraded) == submission
        assert spec_only["spec"]["display_name"] == "Imported"
        assert spec_only["spec"]["dimensions"] == [3, 4, None]
        assert BuildSpec.from_json(spec_only["spec"]).category is BuildCategory.OTHER

        command.downgrade(config, f"{SUBMISSION_SPEC_PAYLOAD_REVISION}-1")
        assert receipts() == [finalized, {**created, "capture_dimensions": {"width": 3, "height": 4, "depth": None}}]
    finally:
        engine.dispose()


def test_door_timings_move_from_variants_onto_the_build(
    migration_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    parent = "c3e8b1a74d06"
    command.upgrade(config, parent)
    engine = create_engine(migration_database_url)
    timings = text("""
        SELECT opening_time, opening_visible_time, closing_time, closing_visible_time,
               opening_reset_time, closing_reset_time
        FROM entrances WHERE build_id = :id
    """)
    try:
        with engine.begin() as connection:
            _begin_build_edit(connection)
            account = connection.scalar(text("INSERT INTO accounts DEFAULT VALUES RETURNING id"))
            build_id = connection.scalar(
                text(
                    "INSERT INTO builds (submission_status, category, submitter_account_id, ai_generated) "
                    "VALUES (1, 'Door', :account, false) RETURNING id"
                ),
                {"account": account},
            )
            params = {"id": build_id}
            # The build's edited opening time wins; empty slots fill from default, then legacy.
            connection.execute(
                text("INSERT INTO entrances (build_id, door_width, door_height, opening_time) VALUES (:id, 2, 2, 4)"),
                params,
            )
            connection.execute(text("INSERT INTO doors (build_id, orientation) VALUES (:id, 'Door')"), params)
            connection.execute(
                text("""
                INSERT INTO door_timing_variants (build_id, label, opening_time, closing_time, opening_reset_time)
                VALUES (:id, 'legacy', 9, 9, 9), (:id, 'default', 5, NULL, 1)
                """),
                params,
            )
            snapshot = connection.scalar(text("SELECT build_history_snapshot_v1(:id)"), params)
            assert "door_timing_variants" in snapshot

        command.upgrade(config, "98cd9e9d4982")
        with engine.connect() as connection:
            assert connection.execute(timings, params).one() == (4, None, 9, None, 1, None)
            assert "door_timing_variants" not in connection.scalar(
                text("SELECT build_history_snapshot_v1(:id)"), params
            )
            assert connection.scalar(text("SELECT count(*) FROM record_recompute_queue WHERE scope_key = 'door'")) == 1

        command.downgrade(config, parent)
        with engine.begin() as connection:
            connection.execute(
                text("INSERT INTO door_timing_variants (build_id, label, opening_time) VALUES (:id, 'parallel', 3)"),
                params,
            )
        with pytest.raises(DBAPIError, match="Measured timing variants exist"):
            command.upgrade(config, "98cd9e9d4982")
    finally:
        engine.dispose()


def test_version_catalogue_preserves_numbered_releases_on_round_trip(
    migration_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQUID_DATABASE_URL", migration_database_url)
    config = Config(toml_file="pyproject.toml")
    command.upgrade(config, "a84d2e0637bc")
    engine = create_engine(migration_database_url)
    try:
        with engine.begin() as connection:
            ids = (
                connection.execute(
                    text("""
                INSERT INTO versions (edition, major_version, minor_version, patch_number, data_version)
                VALUES ('Java', 42, 10, 0, 100), ('Java', 42, 2, 0, 99) RETURNING id
            """)
                )
                .scalars()
                .all()
            )
        command.upgrade(config, "c14a3062ef59")
        with engine.begin() as connection:
            rows = connection.execute(
                text("""
                SELECT id, label, release_kind, data_version FROM versions
                WHERE label LIKE '42.%' ORDER BY sort_order
            """)
            ).all()
            assert rows == [(ids[1], "42.2.0", "release", 99), (ids[0], "42.10.0", "release", 100)]
        command.downgrade(config, "a84d2e0637bc")
        with engine.begin() as connection:
            assert connection.execute(
                text("""
                SELECT id, minor_version FROM versions WHERE major_version = 42 ORDER BY minor_version
            """)
            ).all() == [(ids[1], 2), (ids[0], 10)]
    finally:
        engine.dispose()
