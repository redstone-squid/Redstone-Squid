"""Permission precedence and role expansion checked with examples and generated rules."""

from typing import Any

import pytest
from hypothesis import given
from whenever import Instant

from squid.core.actors import UserActor
from squid.core.permissions.domain import (
    CATALOGUE,
    Effect,
    Origin,
    Pattern,
    Reason,
    RoleCycleError,
    RoleSpec,
    Rule,
    SubjectKind,
    expand_role,
    resolve,
)

from .strategies import GUILD_ID, node_names, patterns, rule_sets

MEMBER = UserActor(account_id=1, guild_id=GUILD_ID)


def allow(raw: str, **overrides: Any) -> Rule:
    return Rule(pattern=Pattern.parse(raw), effect=Effect.ALLOW, **overrides)


def deny(raw: str, **overrides: Any) -> Rule:
    return Rule(pattern=Pattern.parse(raw), effect=Effect.DENY, **overrides)


class TestExamples:
    def test_specificity_beats_deny(self) -> None:
        """`build.**` denied, one leaf allowed: the narrower statement wins."""
        decision = resolve(
            "build.submission.approve",
            MEMBER,
            [deny("build.**"), allow("build.submission.approve")],
        )

        assert decision.allowed
        assert decision.trace[-1].lost_on == "specificity"

    def test_deny_breaks_a_complete_tie(self) -> None:
        """Deny wins when scope, specificity, subject, and origin are tied."""
        role = {"subject_kind": SubjectKind.ACCOUNT, "origin": Origin.ROLE}
        decision = resolve(
            "build.submission.approve",
            MEMBER,
            [allow("build.submission.approve", **role), deny("build.submission.approve", **role)],
        )

        assert not decision.allowed
        assert decision.trace[-1].lost_on == "effect"

    def test_a_rule_from_another_guild_is_ignored(self) -> None:
        decision = resolve("settings.server.edit", MEMBER, [allow("settings.**", scope_guild_id=GUILD_ID + 1)])

        assert decision.reason is Reason.DEFAULT

    def test_an_expired_rule_is_ignored(self) -> None:
        now = Instant.from_utc(2026, 8, 13, 12)
        rule = allow("build.**", expires_at=now.subtract(seconds=1))

        assert resolve("build.submission.edit", MEMBER, [rule], now=now).reason is Reason.DEFAULT
        assert resolve("build.submission.edit", MEMBER, [rule], now=now.subtract(hours=1)).allowed


class TestRoleExpansion:
    def test_a_parent_subtracts_from_what_it_inherits(self) -> None:
        roles = {
            "helper": RoleSpec("helper", includes=("build.**",)),
            "moderator": RoleSpec("moderator", excludes=("@diagnostic",), includes_roles=("helper",)),
        }
        expansion = expand_role("moderator", roles)

        assert Pattern.parse("build.**") in expansion.includes
        assert expansion.excluded == {node.name for node in CATALOGUE.expand("@diagnostic")}

    def test_a_cycle_is_rejected(self) -> None:
        """An incomplete exclusion traversal must never broaden a grant."""
        roles = {
            "a": RoleSpec("a", includes=("build.**",), includes_roles=("b",)),
            "b": RoleSpec("b", includes=("vote.**",), includes_roles=("a",)),
        }

        with pytest.raises(RoleCycleError):
            expand_role("a", roles)


@given(name=node_names(), ruleset=rule_sets(), pattern=patterns())
def test_p8_forbid_denies_regardless_of_everything_else(name: str, ruleset: list[Rule], pattern: str) -> None:
    """P8: a matching forbid overrides other rules for an ordinary subject."""
    forbid = Rule(pattern=Pattern.parse(pattern), effect=Effect.FORBID)
    decision = resolve(name, MEMBER, [*ruleset, forbid])

    if forbid.matches(CATALOGUE[name]):
        assert not decision.allowed
        assert decision.reason is Reason.FORBIDDEN
