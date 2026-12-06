"""Submission payloads carry the submitted build as a BuildSpec.

Finalization payloads (schema 1) held the build as typed door, extender or general
details beside its other facts. Schema 2 holds the envelope, the tag keys and a `spec`
in `BuildSpec.to_json` form. Jobs, their immutable inputs and the receipts they leave
in `build_submissions` move to it, with digests recomputed. Receipts written by the
build-creation trigger keep only a few facts, now under `spec` too. The check that barred
sponsors from a retired schema 2 goes.

Revision ID: e7c2a9d41f36
Revises: d4a8b3c61e07
"""

import copy
import hashlib
import json
from collections.abc import Callable

import sqlalchemy as sa
from alembic_utils.pg_function import PGFunction
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "e7c2a9d41f36"
down_revision = "d4a8b3c61e07"
branch_labels = None
depends_on = None

_FUNCTION = "CREATE FUNCTION public.record_submission_decision() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nDECLARE\n    target_revision bigint;\n    decided_status integer;\nBEGIN\n    IF TG_TABLE_NAME = 'vote_sessions' THEN\n        IF NEW.result IN ('denied', 'cancelled') THEN\n            UPDATE public.build_submissions SET decision = CASE NEW.result WHEN 'denied' THEN 'rejected' ELSE 'cancelled' END\n            WHERE edit_vote_id = NEW.id AND decision = 'pending';\n        END IF;\n    ELSE\n        SELECT build_revision, (snapshot #>> '{build,submission_status}')::integer\n        INTO target_revision, decided_status FROM public.build_history_states WHERE id = NEW.after_state_id;\n        IF NEW.operation = 'create' THEN\n            INSERT INTO public.build_submissions (build_id, submitter_account_id, content)\n            SELECT b.id, b.submitter_account_id, jsonb_build_object('spec', jsonb_build_object(\n                'category', b.category, 'display_name', b.display_name, 'description', b.description,\n                'version_spec', b.version_spec, 'dimensions', jsonb_build_array(b.width, b.height, b.depth)))\n            FROM public.builds b WHERE b.id = NEW.build_id AND b.submitter_account_id IS NOT NULL\n            ON CONFLICT (build_id) WHERE edit_vote_id IS NULL DO NOTHING;\n        END IF;\n        IF NEW.source = 'build_edit_vote' AND NEW.correlation_kind = 'vote_session' THEN\n            UPDATE public.build_submissions SET decision = 'approved', decided_revision = target_revision\n            WHERE edit_vote_id = NEW.correlation_id::bigint AND decision = 'pending';\n        END IF;\n        IF NEW.before_state_id IS NOT NULL THEN\n            UPDATE public.build_submissions SET decision = 'stale'\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NOT NULL AND decision = 'pending'\n                AND base_revision IS DISTINCT FROM target_revision;\n            UPDATE public.vote_sessions v SET status = 'closed', result = 'cancelled'\n            FROM public.build_vote_sessions t\n            WHERE v.id = t.vote_session_id AND t.build_id = NEW.build_id AND v.status = 'open'\n                AND coalesce(t.proposal_revision, t.reviewed_revision) IS DISTINCT FROM target_revision;\n        END IF;\n        IF NEW.operation = 'delete' THEN\n            UPDATE public.build_submissions SET decision = 'cancelled'\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision = 'pending';\n        ELSIF decided_status = 0 AND NEW.before_state_id IS NOT NULL THEN\n            UPDATE public.build_submissions SET decision = 'pending', decided_revision = NULL\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL;\n            PERFORM public.publish_domain_event('build.review_requested', 1::smallint, 'build', NEW.build_id, jsonb_build_object('revision', target_revision));\n        ELSIF decided_status IN (1, 2) THEN\n            UPDATE public.build_submissions SET decision = CASE decided_status WHEN 1 THEN 'approved' ELSE 'rejected' END,\n                decided_revision = target_revision\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision = 'pending';\n        END IF;\n    END IF;\n    RETURN NULL;\nEND;\n$$;"
_OLD_FUNCTION = "CREATE FUNCTION public.record_submission_decision() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nDECLARE\n    target_revision bigint;\n    decided_status integer;\nBEGIN\n    IF TG_TABLE_NAME = 'vote_sessions' THEN\n        IF NEW.result IN ('denied', 'cancelled') THEN\n            UPDATE public.build_submissions SET decision = CASE NEW.result WHEN 'denied' THEN 'rejected' ELSE 'cancelled' END\n            WHERE edit_vote_id = NEW.id AND decision = 'pending';\n        END IF;\n    ELSE\n        SELECT build_revision, (snapshot #>> '{build,submission_status}')::integer\n        INTO target_revision, decided_status FROM public.build_history_states WHERE id = NEW.after_state_id;\n        IF NEW.operation = 'create' THEN\n            INSERT INTO public.build_submissions (build_id, submitter_account_id, content)\n            SELECT b.id, b.submitter_account_id, jsonb_strip_nulls(jsonb_build_object(\n                'display_name', b.display_name, 'description', b.description, 'category', b.category,\n                'version_compatibility', b.version_spec, 'capture_dimensions',\n                jsonb_build_object('width', b.width, 'height', b.height, 'depth', b.depth)))\n            FROM public.builds b WHERE b.id = NEW.build_id AND b.submitter_account_id IS NOT NULL\n            ON CONFLICT (build_id) WHERE edit_vote_id IS NULL DO NOTHING;\n        END IF;\n        IF NEW.source = 'build_edit_vote' AND NEW.correlation_kind = 'vote_session' THEN\n            UPDATE public.build_submissions SET decision = 'approved', decided_revision = target_revision\n            WHERE edit_vote_id = NEW.correlation_id::bigint AND decision = 'pending';\n        END IF;\n        IF NEW.before_state_id IS NOT NULL THEN\n            UPDATE public.build_submissions SET decision = 'stale'\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NOT NULL AND decision = 'pending'\n                AND base_revision IS DISTINCT FROM target_revision;\n            UPDATE public.vote_sessions v SET status = 'closed', result = 'cancelled'\n            FROM public.build_vote_sessions t\n            WHERE v.id = t.vote_session_id AND t.build_id = NEW.build_id AND v.status = 'open'\n                AND coalesce(t.proposal_revision, t.reviewed_revision) IS DISTINCT FROM target_revision;\n        END IF;\n        IF NEW.operation = 'delete' THEN\n            UPDATE public.build_submissions SET decision = 'cancelled'\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision = 'pending';\n        ELSIF decided_status = 0 AND NEW.before_state_id IS NOT NULL THEN\n            UPDATE public.build_submissions SET decision = 'pending', decided_revision = NULL\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL;\n            PERFORM public.publish_domain_event('build.review_requested', 1::smallint, 'build', NEW.build_id, jsonb_build_object('revision', target_revision));\n        ELSIF decided_status IN (1, 2) THEN\n            UPDATE public.build_submissions SET decision = CASE decided_status WHEN 1 THEN 'approved' ELSE 'rejected' END,\n                decided_revision = target_revision\n            WHERE build_id = NEW.build_id AND edit_vote_id IS NULL AND decision = 'pending';\n        END IF;\n    END IF;\n    RETURN NULL;\nEND;\n$$;"

_ENVELOPE = (
    "source_draft_id",
    "owner_account_id",
    "origin",
    "schema_id",
    "schema_revision",
    "sponsor_attribution",
    "source_installation_id",
    "sponsor",
    "schematic_policy",
    "ai_generated",
    "artifacts",
)
_SIDES = ("width", "height", "depth")
_DOOR_TIMINGS = {
    "normal_opening_time": "opening",
    "normal_closing_time": "closing",
    "visible_opening_time": "visible_opening",
    "visible_closing_time": "visible_closing",
    "opening_reset_time": "opening_reset",
    "closing_reset_time": "closing_reset",
}
_EXTENDER_DIRECTIONS = {"horizontal": "Horizontal", "vertical_up": "Upward", "vertical_down": "Downward"}


def _spec(document: dict) -> dict:
    """The spec behind a schema 1 payload or an older receipt."""
    category = str(document.get("category") or "").title() or None
    sides = document.get("capture_dimensions") or {}
    old = document.get("details") or {}
    timing = old.get("timing") or {}
    details: dict | None = None
    if category in {"Door", "Entrance"}:
        opening = old.get("opening") or {}
        details = {
            "door_dimensions": [opening.get(side) for side in _SIDES],
            **{name: timing.get(key) for name, key in _DOOR_TIMINGS.items()},
        }
        if category == "Door":
            orientation = old.get("orientation")
            details |= {
                "orientation": orientation.title() if orientation else None,
                "parameterization": old.get("expansion"),
            }
    elif category == "Extender":
        details = {
            "orientation": _EXTENDER_DIRECTIONS.get(old.get("orientation") or ""),
            "extension_length": old.get("extension_length"),
            "extender_type": None,
            "extension_time": timing.get("extension"),
            "retraction_time": timing.get("retraction"),
        }
    source_version = document.get("source_version")
    return {
        "category": category,
        "display_name": document.get("display_name"),
        "description": document.get("description"),
        "dimensions": [sides.get(side) for side in _SIDES],
        "version_spec": document.get("version_compatibility"),
        "versions": [source_version] if source_version else [],
        "patterns": [],
        "wiring_placement_restrictions": [],
        "animated_restrictions": [],
        "component_restrictions": [],
        "miscellaneous_restrictions": [],
        "unresolved": {"restrictions": [], "patterns": []},
        "credits": document.get("credits", []),
        "links": document.get("links", []),
        "completion_time": document.get("completion"),
        "server_address": None,
        "server_coordinates": None,
        "server_command": None,
        "details": details,
    }


def _rewrite(payload: dict) -> dict:
    version = payload.get("payload_schema")
    if version == 2:
        return payload
    if version != 1:
        message = "Cannot rewrite an unknown finalization payload schema"
        raise RuntimeError(message)
    document = copy.deepcopy(payload)
    tags = document.get("tags") or document["taxonomy"]
    showcase = [{"key": key, "value": None} for key in tags.pop("showcase_tag_keys", [])]
    tags["showcase_tags"] = [*showcase, *tags.get("showcase_tags", [])]
    tags["pattern_keys"] = document["details"].get("pattern_keys", [])
    tags["pattern_proposals"] = document["details"].get("pattern_proposals", [])
    return {
        "payload_schema": 2,
        **{key: document[key] for key in _ENVELOPE},
        "spec": _spec(document),
        "tags": tags,
    }


def _restore(payload: dict) -> dict:
    if payload.get("payload_schema") != 2:
        message = "Cannot restore an unknown finalization payload schema"
        raise RuntimeError(message)
    document = copy.deepcopy(payload)
    spec = document["spec"]
    tags = document["tags"]
    patterns = {"pattern_keys": tags.pop("pattern_keys"), "pattern_proposals": tags.pop("pattern_proposals")}
    category = spec["category"].lower()
    old = spec["details"] or {}
    if category == "door":
        details = {
            "kind": "door",
            "expansion": old["parameterization"],
            "opening": dict(zip(_SIDES, old["door_dimensions"], strict=True)),
            "orientation": old["orientation"].lower() if old["orientation"] else None,
            **patterns,
            "timing": {key: old[name] for name, key in _DOOR_TIMINGS.items()},
        }
    elif category == "extender":
        directions = {stored: answer for answer, stored in _EXTENDER_DIRECTIONS.items()}
        details = {
            "kind": "extender",
            "orientation": directions.get(old["orientation"] or ""),
            "extension_length": old["extension_length"],
            **patterns,
            "timing": {"extension": old["extension_time"], "retraction": old["retraction_time"]},
        }
    else:
        details = {"kind": "general", **patterns}
    return {
        "payload_schema": 1,
        **{key: document[key] for key in _ENVELOPE},
        "category": category,
        "display_name": spec["display_name"],
        "description": spec["description"],
        "credits": spec["credits"],
        "links": spec["links"],
        "capture_dimensions": dict(zip(_SIDES, spec["dimensions"], strict=True)),
        "source_version": spec["versions"][0] if spec["versions"] else None,
        "version_compatibility": spec["version_spec"],
        "completion": spec["completion_time"],
        "tags": tags,
        "details": details,
    }


def _rewrite_receipt(content: dict) -> dict:
    if "payload_schema" in content:
        return _rewrite(content)
    if not content or "spec" in content:
        return content
    # Written by the build-creation trigger, or before receipts held whole payloads.
    return {"spec": _spec(content)}


def _restore_receipt(content: dict) -> dict:
    if content.get("payload_schema") == 2:
        return _restore(content)
    spec = content.get("spec")
    if spec is None:
        return content
    return {
        key: value
        for key, value in {
            "display_name": spec.get("display_name"),
            "description": spec.get("description"),
            "category": spec.get("category"),
            "version_compatibility": spec.get("version_spec"),
            "capture_dimensions": dict(zip(_SIDES, spec.get("dimensions") or [None] * 3, strict=True)),
        }.items()
        if value is not None
    }


def _digest(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _migrate(rewrite: Callable[[dict], dict], rewrite_receipt: Callable[[dict], dict]) -> None:
    connection = op.get_bind()
    # The migration transaction holds the table lock, so a failure also restores the trigger.
    op.execute("ALTER TABLE submission_finalization_inputs DISABLE TRIGGER submission_finalization_inputs_immutable")
    for name, identity in [("submission_finalization_jobs", "id"), ("submission_finalization_inputs", "job_id")]:
        table = sa.table(
            name, sa.column(identity, sa.Uuid()), sa.column("payload", JSONB()), sa.column("payload_sha256", sa.Text())
        )
        rows = connection.execute(
            sa.select(table.c[identity], table.c.payload, table.c.payload_sha256).where(table.c.payload.is_not(None))
        ).all()
        for row_id, payload, digest in rows:
            if _digest(payload) != digest:
                message = "Cannot rewrite a finalization payload with a conflicting digest"
                raise RuntimeError(message)
            rewritten = rewrite(payload)
            connection.execute(
                table.update()
                .where(table.c[identity] == row_id)
                .values(payload=rewritten, payload_sha256=_digest(rewritten))
            )
    op.execute("ALTER TABLE submission_finalization_inputs ENABLE TRIGGER submission_finalization_inputs_immutable")
    receipts = sa.table("build_submissions", sa.column("id", sa.BigInteger()), sa.column("content", JSONB()))
    rows = connection.execute(
        sa.select(receipts.c.id, receipts.c.content).where(sa.column("edit_vote_id").is_(None))
    ).all()
    for row_id, content in rows:
        rewritten = rewrite_receipt(content)
        if rewritten != content:
            connection.execute(receipts.update().where(receipts.c.id == row_id).values(content=rewritten))


def upgrade() -> None:
    op.replace_entity(PGFunction.from_sql(_FUNCTION))
    # It barred sponsors from a schema 2 retired before this one, and would bar them from this one.
    op.drop_constraint("submission_finalization_jobs_legacy_sponsor_forbidden", "submission_finalization_jobs")
    _migrate(_rewrite, _rewrite_receipt)


def downgrade() -> None:
    _migrate(_restore, _restore_receipt)
    op.create_check_constraint(
        "submission_finalization_jobs_legacy_sponsor_forbidden",
        "submission_finalization_jobs",
        "payload IS NULL OR NOT (payload ->> 'payload_schema' = '2' AND payload ->> 'sponsor_attribution' = 'true')",
    )
    op.replace_entity(PGFunction.from_sql(_OLD_FUNCTION))
