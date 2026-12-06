"""Store inferred builds as build specs.

Inference candidates and recalculation proposals kept their own flat copies of a build's
fields. Both now store a `BuildSpec`, whose door and extender fields sit under `details`, with
unresolved names in `unresolved` instead of an `extra_info` object. The proposals' `facts`
column becomes `spec`.

Neither payload ever held creator names apart from structured credits, so `creators_ign` is
dropped. Nothing read the other retired fields, such as an inferred build's tag assignments.
"""

from collections.abc import Mapping

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "c9e1f47a2b85"
down_revision = "b2d47e9a6c13"
branch_labels = None
depends_on = None

_RESTRICTIONS = (
    "wiring_placement_restrictions",
    "animated_restrictions",
    "component_restrictions",
    "miscellaneous_restrictions",
)


def _unresolved(info: Mapping[str, object]) -> dict[str, object]:
    restrictions = info.get("unknown_restrictions") or {}
    assert isinstance(restrictions, dict)
    return {
        "restrictions": [[field, name] for field, names in restrictions.items() for name in names],
        "patterns": list(info.get("unknown_patterns") or []),  # type: ignore[arg-type]
    }


def _spec(old: Mapping[str, object], details: dict[str, object] | None, info: Mapping[str, object]) -> dict:
    return {
        "category": old.get("category"),
        "display_name": old.get("display_name"),
        "description": old.get("description"),
        "dimensions": [old.get("width"), old.get("height"), old.get("depth")],
        "version_spec": old.get("version_spec"),
        "versions": list(old.get("versions") or []),  # type: ignore[arg-type]
        "patterns": list(old.get("patterns") or []),  # type: ignore[arg-type]
        **{name: list(old.get(name) or []) for name in _RESTRICTIONS},  # type: ignore[arg-type]
        "unresolved": _unresolved(info),
        "credits": list(old.get("credits") or []),  # type: ignore[arg-type]
        "links": list(old.get("links") or []),  # type: ignore[arg-type]
        "completion_time": old.get("completion_time"),
        "details": details,
    }


def _door(old: Mapping[str, object], orientation: str, parameterization: str) -> dict[str, object]:
    return {
        "orientation": old.get(orientation),
        "parameterization": old.get(parameterization),
        "door_dimensions": [old.get("door_width"), old.get("door_height"), old.get("door_depth")],
        "normal_opening_time": old.get("normal_opening_time"),
        "normal_closing_time": old.get("normal_closing_time"),
        "visible_opening_time": old.get("visible_opening_time"),
        "visible_closing_time": old.get("visible_closing_time"),
    }


def _candidate(old: Mapping[str, object]) -> dict[str, object]:
    door = _door(old, "door_orientation", "door_expansion")
    extender = {
        "orientation": old.get("extender_orientation"),
        "extension_length": old.get("extension_length"),
        "extender_type": old.get("extender_type"),
        "extension_time": old.get("extension_time"),
        "retraction_time": old.get("retraction_time"),
    }
    match old.get("category"):
        case "Door":
            details: dict[str, object] | None = door
        case "Extender":
            details = extender
        case None:
            # An undecided candidate kept whichever category's details inference found.
            details = (
                door
                if any(value not in (None, [None, None, None]) for value in door.values())
                else extender
                if any(value is not None for value in extender.values())
                else None
            )
        case _:
            details = None
    info = old.get("extra_info") or {}
    assert isinstance(info, dict)
    return {
        "spec": _spec(old, details, info),
        "source_messages": list(old.get("source_messages") or []),  # type: ignore[arg-type]
        "review_notes": list(info.get("inference_review_notes") or []),
    }


def _proposal_spec(old: Mapping[str, object]) -> dict[str, object]:
    # Recalculation kept door fields whatever the category, so only a door keeps them.
    details = _door(old, "door_orientation", "door_parameterization") if old.get("category") == "Door" else None
    return _spec(old, details, {})


def upgrade() -> None:
    connection = op.get_bind()
    runs = sa.table("submission_inference_runs", sa.column("id"), sa.column("candidates", JSONB))
    for run_id, candidates in connection.execute(sa.select(runs.c.id, runs.c.candidates)):
        if candidates:
            connection.execute(
                runs.update().where(runs.c.id == run_id).values(candidates=[_candidate(item) for item in candidates])
            )

    op.alter_column("submission_revision_proposals", "facts", new_column_name="spec")
    proposals = sa.table("submission_revision_proposals", sa.column("id"), sa.column("spec", JSONB))
    for proposal_id, facts in connection.execute(sa.select(proposals.c.id, proposals.c.spec)):
        connection.execute(proposals.update().where(proposals.c.id == proposal_id).values(spec=_proposal_spec(facts)))


def _flat(spec: Mapping[str, object]) -> dict[str, object]:
    width, height, depth = spec["dimensions"]  # type: ignore[misc]
    unresolved = spec["unresolved"]
    assert isinstance(unresolved, dict)
    restrictions: dict[str, list[str]] = {}
    for field, name in unresolved["restrictions"]:
        restrictions.setdefault(field, []).append(name)
    info: dict[str, object] = {}
    if restrictions:
        info["unknown_restrictions"] = restrictions
    if unresolved["patterns"]:
        info["unknown_patterns"] = unresolved["patterns"]
    flat = {key: value for key, value in spec.items() if key not in {"dimensions", "unresolved", "details", "links"}}
    flat |= {"width": width, "height": height, "depth": depth, "links": spec["links"], "extra_info": info}
    details = spec.get("details")
    if isinstance(details, dict) and "door_dimensions" in details:
        door_width, door_height, door_depth = details["door_dimensions"]
        flat |= {key: value for key, value in details.items() if key not in {"door_dimensions"}}
        flat |= {"door_width": door_width, "door_height": door_height, "door_depth": door_depth}
    elif isinstance(details, dict):
        flat |= {key: value for key, value in details.items() if key != "orientation"}
        flat["extender_orientation"] = details["orientation"]
    return flat


def downgrade() -> None:
    connection = op.get_bind()
    proposals = sa.table("submission_revision_proposals", sa.column("id"), sa.column("spec", JSONB))
    for proposal_id, spec in connection.execute(sa.select(proposals.c.id, proposals.c.spec)):
        flat = _flat(spec)
        flat["door_orientation"] = flat.pop("orientation", None)
        flat["door_parameterization"] = flat.pop("parameterization", None)
        for key in ("links", "extra_info", "display_name", "versions", "completion_time", "extender_orientation"):
            flat.pop(key, None)
        connection.execute(proposals.update().where(proposals.c.id == proposal_id).values(spec=flat))
    op.alter_column("submission_revision_proposals", "spec", new_column_name="facts")

    runs = sa.table("submission_inference_runs", sa.column("id"), sa.column("candidates", JSONB))
    for run_id, candidates in connection.execute(sa.select(runs.c.id, runs.c.candidates)):
        flattened = []
        for candidate in candidates or []:
            flat = _flat(candidate["spec"])
            flat["door_orientation"] = flat.pop("orientation", None)
            flat["door_expansion"] = flat.pop("parameterization", None)
            if candidate["review_notes"]:
                flat["extra_info"]["inference_review_notes"] = candidate["review_notes"]
            flattened.append(flat | {"source_messages": candidate["source_messages"], "creators_ign": []})
        if flattened:
            connection.execute(runs.update().where(runs.c.id == run_id).values(candidates=flattened))
