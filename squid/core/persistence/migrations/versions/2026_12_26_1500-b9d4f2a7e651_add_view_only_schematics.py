"""Let schematics be viewed but not downloaded, and move drafts to form 29."""

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "b9d4f2a7e651"
down_revision = "a4d7e1c93f58"
branch_labels = None
depends_on = None

_PUBLIC = "('public_view', 'public_download')"
_ATTESTED = "rights_attested_at IS NOT NULL AND rights_attested_by_account_id IS NOT NULL"


def _replace_check(name: str, condition: str) -> None:
    op.drop_constraint(name, "build_schematics", type_="check")
    op.create_check_constraint(name, "build_schematics", condition)


def _replace_index(old: str, new: str, condition: str) -> None:
    op.drop_index(old, table_name="build_schematics")
    op.create_index(new, "build_schematics", ["build_id", "id"], postgresql_where=sa.text(condition))


def _digest(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _move_form(source: int, target: int) -> None:
    connection = op.get_bind()
    connection.execute(
        sa.text("UPDATE submission_drafts SET schema_revision = :target WHERE schema_revision = :source"),
        {"source": source, "target": target},
    )
    rows = connection.execute(
        sa.text(
            "SELECT id, payload, payload_sha256 FROM submission_finalization_jobs "
            "WHERE status IN ('pending', 'claimed') AND (payload->>'schema_revision')::integer = :source FOR UPDATE"
        ),
        {"source": source},
    ).all()
    if not rows:
        return
    op.execute("ALTER TABLE submission_finalization_inputs DISABLE TRIGGER submission_finalization_inputs_immutable")
    for job_id, payload, digest in rows:
        if _digest(payload) != digest:
            msg = "Cannot migrate a finalization payload with a conflicting digest"
            raise RuntimeError(msg)
        payload["schema_revision"] = target
        for table, key in (("submission_finalization_jobs", "id"), ("submission_finalization_inputs", "job_id")):
            connection.execute(
                sa.text(
                    f"UPDATE {table} SET payload = CAST(:payload AS jsonb), payload_sha256 = :sha WHERE {key} = :id"
                ),
                {"payload": json.dumps(payload), "sha": _digest(payload), "id": job_id},
            )
    op.execute("ALTER TABLE submission_finalization_inputs ENABLE TRIGGER submission_finalization_inputs_immutable")


def upgrade() -> None:
    _replace_check(
        "build_schematics_visibility_check",
        "visibility IN ('legacy_unverified', 'reviewer_only', 'public_view', 'public_download')",
    )
    _replace_check(
        "build_schematics_publication_complete",
        f"visibility NOT IN {_PUBLIC} OR ({_ATTESTED} AND (license_code IS NOT NULL) = (visibility = 'public_download'))",
    )
    _replace_check("build_schematics_public_is_published", f"visibility NOT IN {_PUBLIC} OR published_at IS NOT NULL")
    _replace_index(
        "build_schematics_public_download_idx",
        "build_schematics_public_idx",
        f"visibility IN {_PUBLIC} AND withdrawn_at IS NULL",
    )
    _move_form(28, 29)


def downgrade() -> None:
    # Fails if a schematic is view-only: the older code could only hide it or offer the download.
    _replace_check(
        "build_schematics_visibility_check",
        "visibility IN ('legacy_unverified', 'reviewer_only', 'public_download')",
    )
    _replace_check(
        "build_schematics_publication_complete",
        f"visibility <> 'public_download' OR (license_code IS NOT NULL AND {_ATTESTED})",
    )
    _replace_check(
        "build_schematics_public_is_published", "visibility <> 'public_download' OR published_at IS NOT NULL"
    )
    _replace_index(
        "build_schematics_public_idx",
        "build_schematics_public_download_idx",
        "visibility = 'public_download' AND withdrawn_at IS NULL",
    )
    _move_form(29, 28)
