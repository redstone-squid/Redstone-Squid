"""Permission precedence and role expansion checked with examples and generated rules."""

import dataclasses
from typing import Any

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from whenever import Instant

from squid.core.actors import UserActor
from squid.core.permissions.domain import (
    CATALOGUE,
    Decision,
    Default,
    Effect,
    MissingRoleError,
    NodeScope,
    Origin,
    Pattern,
    Reason,
    RoleCycleError,
    RoleDepthError,
    RoleSpec,
    Rule,
    SubjectKind,
    expand_role,
    resolve,
    resolve_many,
)
from squid.core.permissions.domain.models import RolePermissionSubject

from .strategies import GUILD_ID, node_names, patterns, rule_sets

MEMBER = UserActor(account_id=1, guild_id=GUILD_ID)


def allow(raw: str, **overrides: Any) -> Rule:
    return Rule(pattern=Pattern.parse(raw), effect=Effect.ALLOW, **overrides)


def deny(raw: str, **overrides: Any) -> Rule:
    return Rule(pattern=Pattern.parse(raw), effect=Effect.DENY, **overrides)


def signature(decision: Decision) -> tuple[object, ...]:
    """Select the decision and trace fields compared across rule orderings."""
    return (
        decision.node,
        decision.allowed,
        decision.reason,
        tuple((step.rule, step.decisive, step.lost_on) for step in decision.trace),
    )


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

    def test_an_account_rule_outranks_a_discord_role_rule(self) -> None:
        decision = resolve(
            "build.submission.edit",
            MEMBER,
            [
                allow(
                    "build.submission.edit",
                    subject_kind=SubjectKind.DISCORD_ROLE,
                    origin=Origin.DISCORD_ROLE_GRANT,
                ),
                deny("build.submission.edit", subject_kind=SubjectKind.ACCOUNT),
            ],
        )

        assert not decision.allowed
        assert decision.trace[-1].lost_on == "subject"

    def test_an_explicit_rule_outranks_the_guild_admin_bridge(self) -> None:
        decision = resolve(
            "settings.server.edit",
            MEMBER,
            [
                allow("settings.**", origin=Origin.GUILD_ADMIN_BRIDGE, scope_guild_id=GUILD_ID),
                deny("settings.server.edit", origin=Origin.ACCOUNT_GRANT),
            ],
        )

        assert not decision.allowed

    def test_a_rule_from_another_guild_is_ignored(self) -> None:
        decision = resolve("settings.server.edit", MEMBER, [allow("settings.**", scope_guild_id=GUILD_ID + 1)])

        assert decision.reason is Reason.DEFAULT

    def test_an_expired_rule_is_ignored(self) -> None:
        now = Instant.from_utc(2026, 8, 13, 12)
        rule = allow("build.**", expires_at=now.subtract(seconds=1))

        assert resolve("build.submission.edit", MEMBER, [rule], now=now).reason is Reason.DEFAULT
        assert resolve("build.submission.edit", MEMBER, [rule], now=now.subtract(hours=1)).allowed

    def test_resolve_many_answers_a_whole_capability_set(self) -> None:
        rule = allow("vote.**", scope_guild_id=GUILD_ID)
        nodes = ["vote.log_delete.cast", "vote.weight.staff", "build.submission.approve"]

        assert resolve_many(nodes, MEMBER, [rule]) == {"vote.log_delete.cast", "vote.weight.staff"}


class TestRoleExpansion:
    def test_a_parent_subtracts_from_what_it_inherits(self) -> None:
        roles = {
            "helper": RoleSpec("helper", includes=("build.**",)),
            "moderator": RoleSpec("moderator", excludes=("@diagnostic",), includes_roles=("helper",)),
        }
        expansion = expand_role("moderator", roles)

        assert Pattern.parse("build.**") in expansion.includes
        assert expansion.excluded == {node.name for node in CATALOGUE.expand("@diagnostic")}

    def test_a_childs_subtraction_survives_into_the_parent(self) -> None:
        roles = {
            "helper": RoleSpec("helper", includes=("build.**",), excludes=("build.submission.approve",)),
            "moderator": RoleSpec("moderator", includes_roles=("helper",)),
        }

        assert "build.submission.approve" in expand_role("moderator", roles).excluded

    def test_a_cycle_is_rejected(self) -> None:
        """An incomplete exclusion traversal must never broaden a grant."""
        roles = {
            "a": RoleSpec("a", includes=("build.**",), includes_roles=("b",)),
            "b": RoleSpec("b", includes=("vote.**",), includes_roles=("a",)),
        }

        with pytest.raises(RoleCycleError):
            expand_role("a", roles)

    def test_depth_is_capped(self) -> None:
        roles = {
            str(index): RoleSpec(str(index), includes=(f"a{index}.b.c",), includes_roles=(str(index + 1),))
            for index in range(20)
        }
        with pytest.raises(RoleDepthError):
            expand_role("0", roles, max_depth=3)


@given(name=node_names(), ruleset=rule_sets(), data=st.data())
def test_p1_the_decision_does_not_depend_on_rule_order(name: str, ruleset: list[Rule], data: st.DataObject) -> None:
    """P1: database row order must not change the decision or its explanation."""
    shuffled = data.draw(st.permutations(ruleset))

    assert signature(resolve(name, MEMBER, ruleset)) == signature(resolve(name, MEMBER, shuffled))


@given(name=node_names(), ruleset=rule_sets(include_forbid=False))
def test_p4_a_guild_scoped_rule_never_allows_a_global_node(name: str, ruleset: list[Rule]) -> None:
    """P4: guild-scoped rules leave global capabilities at their catalogue defaults."""
    guild_only = [dataclasses.replace(rule, scope_guild_id=GUILD_ID) for rule in ruleset]
    decision = resolve(name, MEMBER, guild_only)

    if CATALOGUE[name].scope is NodeScope.GLOBAL:
        assert decision.reason is Reason.DEFAULT
        assert decision.allowed is (CATALOGUE[name].default is Default.ALLOW)


@given(pattern=patterns(), ruleset=rule_sets(include_forbid=False), name=node_names())
def test_p5_a_delegable_grant_cannot_change_a_global_decision(pattern: str, ruleset: list[Rule], name: str) -> None:
    """P5: a guild-scoped grant that selects only guild nodes leaves global decisions unchanged."""
    assume(not CATALOGUE.scopes_reached(pattern) - {NodeScope.GUILD})
    delegated = Rule(pattern=Pattern.parse(pattern), effect=Effect.ALLOW, scope_guild_id=GUILD_ID)

    if CATALOGUE[name].scope is NodeScope.GLOBAL:
        assert resolve(name, MEMBER, [*ruleset, delegated]).allowed == resolve(name, MEMBER, ruleset).allowed


@given(name=node_names(), ruleset=rule_sets(), pattern=patterns())
def test_p8_forbid_denies_regardless_of_everything_else(name: str, ruleset: list[Rule], pattern: str) -> None:
    """P8: a matching forbid overrides other rules for an ordinary subject."""
    forbid = Rule(pattern=Pattern.parse(pattern), effect=Effect.FORBID)
    decision = resolve(name, MEMBER, [*ruleset, forbid])

    if forbid.matches(CATALOGUE[name]):
        assert not decision.allowed
        assert decision.reason is Reason.FORBIDDEN


@pytest.mark.parametrize("subject", [MEMBER, RolePermissionSubject(guild_id=GUILD_ID)])
def test_a_subject_without_an_account_grant_uses_the_guild_rule(subject: UserActor | RolePermissionSubject) -> None:
    """Resolve a guild-role grant even when the subject has no account ID."""
    rule = allow("settings.**", subject_kind=SubjectKind.DISCORD_ROLE, scope_guild_id=GUILD_ID)

    assert resolve("settings.server.edit", subject, [rule]).allowed


def test_missing_role_is_rejected() -> None:
    with pytest.raises(MissingRoleError, match="missing"):
        expand_role("parent", {"parent": RoleSpec("parent", includes_roles=("missing",))})
