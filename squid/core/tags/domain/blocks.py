"""Restrictions that a build's blocks decide.

A tag without one of these rules, such as No Clocks, depends on placement or behaviour, so only
people can tell whether a build meets it. Names leave out the `minecraft:` prefix.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Forbids:
    """The build has none of these blocks. An extended sticky piston's head counts as `sticky_piston`."""

    blocks: frozenset[str]


@dataclass(frozen=True, slots=True)
class OnlyWiring:
    """The build is made of these blocks, quartz-like blocks, pistons and at most one button or lever."""

    blocks: frozenset[str]
    distinctive: frozenset[str]
    """It has at least one of these. Comparators, for one, suit both Zomba and Zombi."""


@dataclass(frozen=True, slots=True)
class NoEntities:
    """The build has no entities."""


type BlockRule = Forbids | OnlyWiring | NoEntities
