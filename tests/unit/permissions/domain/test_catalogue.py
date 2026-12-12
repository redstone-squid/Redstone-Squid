"""The node catalogue's structure and the built-in role definitions."""

import pytest

from squid.core.i18n import tr
from squid.core.permissions.domain import (
    BUILTIN_ROLES,
    BUILTIN_ROLES_BY_KEY,
    CATALOGUE,
    CatalogueBuilder,
    CatalogueError,
    Default,
    NodeScope,
    RoleSpec,
    UnknownPermissionNodeError,
    expand_role,
)


def builtin_leaves(key: str) -> frozenset[str]:
    """The node names a built-in role resolves to right now."""
    roles = {role.key: RoleSpec(role.key, role.includes, role.excludes) for role in BUILTIN_ROLES}
    expansion = expand_role(key, roles)
    reached = {node.name for pattern in expansion.includes for node in CATALOGUE.expand(pattern)}
    return frozenset(reached - expansion.excluded)


def test_unknown_nodes_raise_rather_than_deny() -> None:
    with pytest.raises(UnknownPermissionNodeError):
        _ = CATALOGUE["build.submission.nonexistent"]


class TestBuilder:
    def test_rejects_duplicate_names(self) -> None:
        builder = CatalogueBuilder()
        builder.node("a.b.c", NodeScope.GUILD, tr(t"test-first = first"))

        with pytest.raises(CatalogueError, match="Duplicate"):
            builder.node("a.b.c", NodeScope.GUILD, tr(t"test-second = second"))


class TestBuiltinRoles:
    def test_owner_holds_everything_via_the_root_pattern(self) -> None:
        assert tuple(pattern.raw for pattern in BUILTIN_ROLES_BY_KEY["owner"].includes) == ("**",)
        assert BUILTIN_ROLES_BY_KEY["owner"].excludes == ()
        assert builtin_leaves("owner") == frozenset(CATALOGUE.names)

    def test_guild_admin_reaches_guild_nodes_only(self) -> None:
        """The Manage Server bridge must never confer cross-guild authority."""
        scopes = {CATALOGUE[name].scope for name in builtin_leaves("guild-admin")}

        assert scopes == {NodeScope.GUILD}

    def test_global_admin_withholds_nothing_beyond_those(self) -> None:
        """Catch catalogue additions omitted from the global-admin role.

        Only owner-only capabilities and nodes already allowed by default may be absent.
        """
        withheld = frozenset(CATALOGUE.names) - builtin_leaves("global-admin")
        owner_only = (
            {node.name for node in CATALOGUE.expand("@destructive")}
            | {node.name for node in CATALOGUE.expand("bot.**")}
            | {"perm.grant.global", "role.definition.manage"}
        )
        ungrantable = {node.name for node in CATALOGUE.values() if node.default is Default.ALLOW}

        assert withheld <= owner_only | ungrantable
