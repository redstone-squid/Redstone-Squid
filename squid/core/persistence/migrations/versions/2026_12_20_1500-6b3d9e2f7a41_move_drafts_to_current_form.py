"""Move every draft and queued submission onto form revision 25.

Drafts used to stay on the form revision they started with, so the server kept every
revision and upgraded drafts one step at a time when someone opened them. From now on a
change to the form ships with a migration like this one, and the server only knows the
current revision. Production's oldest drafts are on revision 7.

The changes to answers, by the revision that made them:

- 9: showcase tags became `{"key"}` objects instead of bare keys.
- 13: `ai_generated` left the form.
- 16: image, video and world download links became one `links` list.
- 19: free-text or single-release `version_compatibility` became `compatibility` claims,
  with a chosen server preset moved to `tested_server`.
- 20: a door's expansion moved from the draft's `door_parameterization` column into the
  answers. The column goes.
- 22: a submission's free-text `completion` became a date or, failing that, evidence.
- 25: showcase tags split into `community_tags` and `measurements`. Unofficial showcase
  tag names (`showcase_tag_proposals`) have no place in the new form, which asks for a
  definition with each new tag, so they are dropped, from queued submissions too.

Edit drafts change their answers and their saved build answers alike, so a field nobody
touched still matches and the edit leaves it alone. Pending and claimed finalization jobs
move too; finished ones keep the payload they ran with. A downgrade restores the column but
leaves drafts on revision 25, which the previous release also serves.

Revision ID: 6b3d9e2f7a41
Revises: 9c4f6b2d8e17
"""

import hashlib
import json
from dataclasses import replace

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op
from squid.core.builds.domain.compatibility import CompatibilityChoice
from squid.core.builds.domain.completion import CompletionDate
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.domain.spec import MediaLink
from squid.core.versions.domain import MinecraftVersion

revision = "6b3d9e2f7a41"
down_revision = "9c4f6b2d8e17"
branch_labels = None
depends_on = None

_TARGET = 25
_SCHEMAS = ("build_submission.v1", "build_submission.v1.edit")
_LINK_FIELDS = {"image_urls": "image", "video_urls": "video", "world_download_urls": "world-download"}


def _compatibility(
    choice: str | None, versions: list[str], releases: list[MinecraftVersion], *, picked: bool
) -> tuple[dict | None, str | None]:
    """`compatibility` and `tested_server` answers for a pre-19 compatibility answer.

    From revision 11 a submission picked one release or server preset from a list (`picked`);
    before it, and in edit forms, the answer was free text.
    """
    if picked and choice:
        selected = CompatibilityChoice.parse(choice)
        release = MinecraftVersion.parse(selected.version)
        claims = () if selected.server_only else (ReleaseClaim("exact", release.number),)
        declaration = BuildCompatibility((EditionClaims(release.edition, claims),))
        return declaration.to_json(), selected.option_value if selected.server_key else None
    if not choice and not versions:
        return None, None
    return BuildCompatibility.from_legacy(choice, versions, releases).to_json(), None


def _answers(
    answers: dict, source: int, *, edit: bool, expansion: dict | None, releases: list[MinecraftVersion]
) -> dict:
    answers = dict(answers)
    if source < 9 and isinstance(keys := answers.get("showcase_tags"), list):
        answers["showcase_tags"] = [{"key": key} if isinstance(key, str) else key for key in keys]
    if source < 13:
        answers.pop("ai_generated", None)
    if source < 16:
        links = [
            MediaLink(url.strip(), kind).to_json()
            for field_id, kind in _LINK_FIELDS.items()
            for url in answers.pop(field_id, None) or ()
            if isinstance(url, str) and MediaLink.is_web_url(url.strip())
        ]
        if links:
            answers["links"] = list({link["url"]: link for link in links}.values())
    if source < 19:
        choice = answers.pop("version_compatibility", None)
        versions = answers.pop("versions", None) if edit else None
        compatibility, server = _compatibility(
            choice if isinstance(choice, str) else None,
            [value for value in versions or () if isinstance(value, str)],
            releases,
            picked=not edit and source >= 11,
        )
        if compatibility is not None:
            answers["compatibility"] = compatibility
        if server is not None:
            answers["tested_server"] = server
    if source < 20 and not edit and expansion is not None:
        answers["door_expansion"] = expansion
    if source < 22 and not edit:
        note = answers.pop("completion", None)
        if isinstance(note, str) and note.strip():
            known = CompletionDate.parse(note)
            answers["completion_date" if known is not None else "completion_evidence"] = (
                str(known) if known is not None else note.strip()[:200]
            )
    answers.pop("showcase_tag_proposals", None)
    old_tags = answers.pop("showcase_tags", None)
    if isinstance(old_tags, list) and old_tags:
        tags = [tag for tag in old_tags if isinstance(tag, dict) and isinstance(tag.get("key"), str)]
        answers["community_tags"] = [tag["key"] for tag in tags if tag.get("value") is None]
        answers["measurements"] = [tag for tag in tags if tag.get("value") is not None]
    return answers


def _spec(spec: dict, source: int, releases: list[MinecraftVersion]) -> tuple[dict, str | None]:
    """A queued pre-19 submission's spec with claims instead of `version_spec`."""
    if source >= 19:
        return spec, None
    compatibility, server = _compatibility(spec.get("version_spec"), [], releases, picked=source >= 11)
    return {**spec, "version_spec": None, "compatibility": compatibility}, server


def _digest(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _migrate_drafts(connection: sa.Connection, releases: list[MinecraftVersion]) -> None:
    drafts = sa.table(
        "submission_drafts",
        sa.column("id", sa.Uuid()),
        sa.column("schema_id", sa.Text()),
        sa.column("schema_revision", sa.Integer()),
        sa.column("revision", sa.Integer()),
        sa.column("answers", JSONB()),
        sa.column("edit_source", JSONB()),
        sa.column("door_parameterization", JSONB()),
    )
    rows = connection.execute(
        sa.select(
            drafts.c.id,
            drafts.c.schema_id,
            drafts.c.schema_revision,
            drafts.c.answers,
            drafts.c.edit_source,
            drafts.c.door_parameterization,
        ).where(drafts.c.schema_revision < _TARGET)
    ).all()
    for draft_id, schema_id, source, answers, edit_source, expansion in rows:
        if schema_id not in _SCHEMAS:
            message = f"Cannot migrate a draft on the unknown form {schema_id!r}"
            raise RuntimeError(message)
        edit = edit_source is not None
        values: dict = {
            "schema_revision": _TARGET,
            # A client holding the old answers must reload instead of writing them back.
            "revision": drafts.c.revision + 1,
            "answers": _answers(answers, source, edit=edit, expansion=expansion, releases=releases),
        }
        if edit:
            values["edit_source"] = {
                **edit_source,
                "answers": _answers(edit_source["answers"], source, edit=True, expansion=None, releases=releases),
            }
        connection.execute(drafts.update().where(drafts.c.id == draft_id).values(**values))
        # Keep each job's draft revision fence on the draft it was queued from.
        connection.execute(
            sa.text("UPDATE submission_finalization_jobs SET draft_revision = draft_revision + 1 WHERE draft_id = :id"),
            {"id": draft_id},
        )


def _migrate_jobs(connection: sa.Connection, releases: list[MinecraftVersion]) -> None:
    rows = connection.execute(
        sa.text(
            "SELECT id, payload, payload_sha256 FROM submission_finalization_jobs "
            "WHERE status IN ('pending', 'claimed') AND (payload->>'schema_revision')::integer < :target"
        ),
        {"target": _TARGET},
    ).all()
    # The migration transaction holds the table lock, so a failure also restores the trigger.
    op.execute("ALTER TABLE submission_finalization_inputs DISABLE TRIGGER submission_finalization_inputs_immutable")
    for job_id, payload, digest in rows:
        if _digest(payload) != digest:
            message = "Cannot rewrite a finalization payload with a conflicting digest"
            raise RuntimeError(message)
        spec, server = _spec(payload["spec"], payload["schema_revision"], releases)
        tags = {key: value for key, value in payload["tags"].items() if key != "showcase_proposals"}
        rewritten = {**payload, "schema_revision": _TARGET, "spec": spec, "tags": tags}
        if server is not None:
            rewritten["tested_server"] = server
        values = {"payload": json.dumps(rewritten), "sha": _digest(rewritten), "id": job_id}
        connection.execute(
            sa.text(
                "UPDATE submission_finalization_jobs SET payload = CAST(:payload AS jsonb), payload_sha256 = :sha WHERE id = :id"
            ),
            values,
        )
        connection.execute(
            sa.text(
                "UPDATE submission_finalization_inputs SET payload = CAST(:payload AS jsonb), payload_sha256 = :sha "
                "WHERE job_id = :id"
            ),
            values,
        )
    op.execute("ALTER TABLE submission_finalization_inputs ENABLE TRIGGER submission_finalization_inputs_immutable")


def upgrade() -> None:
    connection = op.get_bind()
    releases = [
        replace(MinecraftVersion.parse(label, edition), position=position)
        for label, edition, position in connection.execute(
            sa.text("SELECT label, edition, sort_order FROM versions ORDER BY edition, sort_order")
        )
    ]
    _migrate_drafts(connection, releases)
    _migrate_jobs(connection, releases)
    op.drop_constraint("submission_drafts_parameterization_check", "submission_drafts")
    op.drop_column("submission_drafts", "door_parameterization")


def downgrade() -> None:
    # Drafts stay on revision 25, which the previous release also serves.
    op.add_column("submission_drafts", sa.Column("door_parameterization", JSONB(), nullable=True))
    op.create_check_constraint(
        "submission_drafts_parameterization_check",
        "submission_drafts",
        "door_parameterization IS NULL OR (category = 'door' AND jsonb_typeof(door_parameterization) = 'object' "
        "AND door_parameterization->'schema_version' = '1'::jsonb) IS TRUE",
    )
