"""Stable API capability identifiers and compatibility bounds.

The identifiers name what the server can do, not what any one client supports, so
a CLI, the web SDK, and a Minecraft plugin negotiate against the same list.
"""

from typing import Final, Literal

type RendererControl = Literal[
    "text",
    "number",
    "choice",
    "multi_choice",
    "duration",
    "boolean",
    "credits",
    "showcase_tags",
    "links",
    "compatibility",
    "door_expansion",
    "movement_modes",
    "build",
]

API_VERSION: Final = "1.1.0"

API_FEATURES: Final = frozenset(
    {
        "build-edit-review-link",
        "cli-device-auth",
        "record-recomputations",
        "submission-drafts",
        "submission-finalization",
        "submission-forms",
        "submission-media",
    }
)

RENDERER_CAPABILITIES: Final = (
    "repeatable_text",
    "typed_credits",
    "showcase_tag_values",
    "link_list",
    "release_claims",
    "door_expansion",
    "movement_modes",
    "build",
)
RENDERER_CONTROLS: Final[tuple[RendererControl, ...]] = (
    "text",
    "number",
    "choice",
    "multi_choice",
    "duration",
    "boolean",
    "credits",
    "showcase_tags",
    "links",
    "compatibility",
    "door_expansion",
    "movement_modes",
    "build",
)
