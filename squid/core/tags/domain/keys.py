"""Stable keys of the official tags that code gives meaning to.

Code refers to tags only by these keys, never by display name, so moderators can rename a tag
without changing how titles or records treat it. A test checks the keys against the seed data.
"""

EXPANDABLE = "expandable"
INFINITELY_EXPANDABLE = "infinitely_expandable"
FINITELY_EXPANDABLE = "finitely_expandable"
EXPANSION_TAGS = frozenset({EXPANDABLE, INFINITELY_EXPANDABLE, FINITELY_EXPANDABLE})
TILEABLE_TAGS = frozenset({"tileable", "full_tileable", "semi_tileable"})

REGULAR = "regular"
"""The default pattern, which titles leave unsaid."""

FLOOR_HIPSTERS = {"full_floor_hipster": "Hipster", "semi_floor_hipster": "Semi Hipster"}
"""Floor hipster doors are named by the hipster alone: "3x3 Hipster", not "Full Floor Hipster 3x3 Door"."""

TRAPDOOR_TAGS = frozenset({"trapdoor", "full_trapdoor"})
