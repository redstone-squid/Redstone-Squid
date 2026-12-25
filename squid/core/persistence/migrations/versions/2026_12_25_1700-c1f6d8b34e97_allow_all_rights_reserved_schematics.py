"""Let schematics be published with all rights reserved, and move drafts to form 27."""

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "c1f6d8b34e97"
down_revision = "b9e4f7c21a63"
branch_labels = None
depends_on = None

_LICENSES = (
    "'cc0_1_0', 'cc_by_4_0', 'cc_by_sa_4_0', 'cc_by_nd_4_0', 'cc_by_nc_4_0', 'cc_by_nc_sa_4_0', 'cc_by_nc_nd_4_0'"
)


def _allow_licenses(codes: str) -> None:
    op.drop_constraint("build_schematics_license_check", "build_schematics", type_="check")
    op.create_check_constraint(
        "build_schematics_license_check", "build_schematics", f"license_code IS NULL OR license_code IN ({codes})"
    )


def _digest(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _move_form(source: int, target: int) -> None:
    # Every stored answer keeps its meaning, so only the revision changes.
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
    _allow_licenses(f"{_LICENSES}, 'all_rights_reserved'")
    _move_form(26, 27)


def downgrade() -> None:
    # Fails while a schematic reserves all rights: no other license may be granted on its owner's behalf.
    _allow_licenses(_LICENSES)
    _move_form(27, 26)
