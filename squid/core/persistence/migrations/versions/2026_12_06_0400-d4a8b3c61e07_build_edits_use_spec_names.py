"""Store build edit proposals in the build spec's vocabulary.

A build edit vote keeps the edit it proposes (`proposal_patch`, and `patch` in its submission's
`content`) and the changes voters saw (`changes`, in both places). Both used the retired patch
names, such as `extra_user_info`, `door_type` and `server_ip`. They now use the names of
`BuildSpec`: door and extender fields go under `details` in the edit and keep their own names in
the changes, the five link lists become one `links` list, and unresolved names use the spec's
encoding.

A proposal that replaced some link lists keeps the build's current links of the other kinds. For
a pending proposal those are the links voters saw, because it applies only at the revision it
was made against. `creators_ign`, `locationality`, `directionality` and `extra_info` are no
longer edit fields; a proposal that used them keeps its other fields.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "d4a8b3c61e07"
down_revision = "c9e1f47a2b85"
branch_labels = None
depends_on = None

_RENAMED = {
    "extra_user_info": "description",
    "door_type": "patterns",
    "server_ip": "server_address",
    "coordinates": "server_coordinates",
    "command_to_get_to_build": "server_command",
    "unresolved_tags": "unresolved",
}
_KEPT = {
    "details_verified",
    "display_name",
    "version_spec",
    "versions",
    "showcase_tags",
    "dimensions",
    "wiring_placement_restrictions",
    "animated_restrictions",
    "component_restrictions",
    "miscellaneous_restrictions",
    "credits",
    "completion_time",
}
_DETAILS = {
    "door_dimensions": "door_dimensions",
    "door_expansion": "parameterization",
    "door_orientation_type": "orientation",
    "extender_orientation": "orientation",
    "normal_opening_time": "normal_opening_time",
    "normal_closing_time": "normal_closing_time",
    "visible_opening_time": "visible_opening_time",
    "visible_closing_time": "visible_closing_time",
    "extension_length": "extension_length",
    "extension_time": "extension_time",
    "retraction_time": "retraction_time",
}
_MEDIA = {
    "image_urls": "image",
    "video_urls": "video",
    "world_download_urls": "world-download",
    "schematic_urls": "schematic",
    "render_urls": "render",
}

type Links = Mapping[str, Sequence[str]]
"""URLs by media type."""


def _links(by_type: Links) -> list[dict[str, str]]:
    return [{"url": url, "media_type": kind} for kind in _MEDIA.values() for url in by_type.get(kind, ())]


def _unresolved(value: Mapping[str, Any] | None) -> dict[str, Any]:
    restrictions = (value or {}).get("unknown_restrictions") or {}
    return {
        "restrictions": [[field, name] for field, names in restrictions.items() for name in names],
        "patterns": list((value or {}).get("unknown_patterns") or []),
    }


def _edit(patch: Mapping[str, Any], current: Links) -> dict[str, Any]:
    edit: dict[str, Any] = {}
    details: dict[str, Any] = {}
    for key, value in patch.items():
        if key in _KEPT:
            edit[key] = value
        elif key in _RENAMED:
            edit[_RENAMED[key]] = _unresolved(value) if key == "unresolved_tags" else value
        elif key in _DETAILS:
            details[_DETAILS[key]] = value
    if details:
        edit["details"] = details
    media = {kind: patch[key] for key, kind in _MEDIA.items() if key in patch}
    if media:
        edit["links"] = _links({**current, **media})
    return edit


def _changes(changes: Sequence[Sequence[Any]], current: Links) -> list[list[Any]]:
    converted: list[list[Any]] = []
    before: dict[str, Sequence[str]] = {}
    after: dict[str, Sequence[str]] = {}
    for key, old, new in changes:
        if key in _MEDIA:
            before[_MEDIA[key]], after[_MEDIA[key]] = old or (), new or ()
        elif key == "unresolved_tags":
            converted.append(["unresolved", _unresolved(old), _unresolved(new)])
        elif key in _KEPT or key in _RENAMED or key in _DETAILS:
            converted.append([_RENAMED.get(key) or _DETAILS.get(key) or key, old, new])
    if before:
        converted.append(["links", _links({**current, **before}), _links({**current, **after})])
    return sorted(converted, key=lambda change: change[0])


def _old_unresolved(value: Any) -> Any:
    if not isinstance(value, dict) or "restrictions" not in value:
        return value
    grouped: dict[str, list[str]] = {}
    for field, name in value["restrictions"]:
        grouped.setdefault(field, []).append(name)
    old: dict[str, Any] = {}
    if grouped:
        old["unknown_restrictions"] = grouped
    if value.get("patterns"):
        old["unknown_patterns"] = value["patterns"]
    return old


def _old_detail(name: str, category: str) -> str:
    if name == "orientation":
        return "extender_orientation" if category == "Extender" else "door_orientation_type"
    if name == "parameterization":
        return "door_expansion"
    return name


def _by_type(links: Sequence[Mapping[str, str]]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for link in links:
        grouped.setdefault(link["media_type"], []).append(link["url"])
    return grouped


def _old_edit(edit: Mapping[str, Any], category: str) -> dict[str, Any]:
    old: dict[str, Any] = {}
    renamed = {new: key for key, new in _RENAMED.items()}
    for key, value in edit.items():
        if key == "details":
            old |= {_old_detail(name, category): detail for name, detail in value.items()}
        elif key == "links":
            grouped = _by_type(value)
            old |= {field: grouped.get(kind, []) for field, kind in _MEDIA.items()}
        elif key == "unresolved":
            old["unresolved_tags"] = _old_unresolved(value)
        else:
            old[renamed.get(key, key)] = value
    return old


def _old_changes(changes: Sequence[Sequence[Any]], category: str) -> list[list[Any]]:
    renamed = {new: key for key, new in _RENAMED.items()}
    details = set(_DETAILS.values())
    converted: list[list[Any]] = []
    for key, old, new in changes:
        if key == "links":
            before, after = _by_type(old or []), _by_type(new or [])
            converted.extend(
                [field, before.get(kind, []), after.get(kind, [])]
                for field, kind in _MEDIA.items()
                if before.get(kind, []) != after.get(kind, [])
            )
        elif key == "unresolved":
            converted.append(["unresolved_tags", _old_unresolved(old), _old_unresolved(new)])
        elif key in details:
            converted.append([_old_detail(key, category), old, new])
        else:
            converted.append([renamed.get(key, key), old, new])
    return sorted(converted, key=lambda change: change[0])


def _rewrite(
    edit: Callable[[Mapping[str, Any], Links, str], dict[str, Any]],
    changes: Callable[[Sequence[Sequence[Any]], Links, str], list[list[Any]]],
) -> None:
    connection = op.get_bind()
    links: dict[int, dict[str, list[str]]] = {}
    for build_id, url, media_type in connection.execute(sa.text("SELECT build_id, url, media_type FROM build_links")):
        links.setdefault(build_id, {}).setdefault(media_type, []).append(url)
    categories = dict(connection.execute(sa.text("SELECT id, category FROM builds")).tuples().all())
    sessions = connection.execute(
        sa.text(
            "SELECT vote_session_id, build_id, proposal_patch, changes FROM build_vote_sessions"
            " WHERE proposal_patch IS NOT NULL"
        )
    )
    for session_id, build_id, patch, session_changes in sessions.all():
        current, category = links.get(build_id, {}), categories.get(build_id, "")
        connection.execute(
            sa.text(
                "UPDATE build_vote_sessions SET proposal_patch = CAST(:patch AS jsonb), changes = CAST(:changes AS jsonb)"
                " WHERE vote_session_id = :id"
            ),
            {
                "id": session_id,
                "patch": json.dumps(edit(patch, current, category)),
                "changes": json.dumps(changes(session_changes, current, category)),
            },
        )
    submissions = connection.execute(
        sa.text("SELECT id, build_id, content FROM build_submissions WHERE edit_vote_id IS NOT NULL")
    )
    for submission_id, build_id, content in submissions.all():
        current, category = links.get(build_id, {}), categories.get(build_id, "")
        content = dict(content)
        if isinstance(content.get("patch"), dict):
            content["patch"] = edit(content["patch"], current, category)
        if isinstance(content.get("changes"), list):
            content["changes"] = changes(content["changes"], current, category)
        connection.execute(
            sa.text("UPDATE build_submissions SET content = CAST(:content AS jsonb) WHERE id = :id"),
            {"id": submission_id, "content": json.dumps(content)},
        )


def upgrade() -> None:
    _rewrite(lambda patch, links, _: _edit(patch, links), lambda changes, links, _: _changes(changes, links))


def downgrade() -> None:
    _rewrite(
        lambda edit, _, category: _old_edit(edit, category),
        lambda changes, _, category: _old_changes(changes, category),
    )
