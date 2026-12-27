"""Load a subject's permission sources and resolve the capabilities they hold.

Direct grants attach patterns to an account or Discord role. Permission-role
assignments attach named bundles of patterns instead; these are Squid roles,
separate from Discord roles. The service expands both sources into rules for the
domain resolver. Discord's Manage Server permission also supplies the built-in
guild-admin role, through what we call the guild-admin bridge.

Assembled rules can be cached across checks. Resolution still evaluates expiry,
scope, and precedence for each requested capability.
"""

from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import replace

from whenever import Instant

from squid.core.actors import Actor, ServiceActor, UserActor
from squid.core.errors import InvalidStateError
from squid.core.permissions.application.cache import SubjectRuleCache, cache_key
from squid.core.permissions.application.ports import PermissionSubject, PermissionUnitOfWork
from squid.core.permissions.application.roles import PermissionRuleSnapshot
from squid.core.permissions.domain import (
    CATALOGUE,
    Catalogue,
    CheckMode,
    Decision,
    Pattern,
    PermissionCheck,
    PermissionNode,
    Reason,
    Rule,
    resolve,
)
from squid.core.permissions.domain.models import MAX_ROLE_RANK, RolePermissionSubject
from squid.core.permissions.errors import require_check
from squid.core.unit_of_work import UnitOfWorkFactory


class PermissionService:
    """Answer permission questions for one subject at a time."""

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[PermissionUnitOfWork],
        catalogue: Catalogue = CATALOGUE,
        cache: SubjectRuleCache | None = None,
    ):
        self._uow_factory = uow_factory
        self._catalogue = catalogue
        self._cache = cache

    @property
    def catalogue(self) -> Catalogue:
        """The node catalogue this service resolves against."""
        return self._catalogue

    async def check(
        self,
        subject: Actor | RolePermissionSubject,
        *nodes: PermissionNode | str,
        uow: PermissionUnitOfWork | None = None,
        mode: CheckMode = "all",
    ) -> PermissionCheck:
        """Evaluate requested nodes once, retaining both grants and denial reasons.

        Supplying `uow` reads its current rules without consulting or populating
        the cache, and leaves its transaction lifecycle to the caller. Otherwise
        the service uses its normal cached lookup.
        """
        rules = (
            await self._rules_for(subject, uow=uow) if isinstance(subject, UserActor | RolePermissionSubject) else ()
        )
        return self._evaluate(subject, nodes, rules, now=Instant.now(), mode=mode)

    async def administrator(self, actor: Actor, *, uow: PermissionUnitOfWork) -> UserActor:
        """Resolve management rank and capabilities from the same uncached role assignments."""
        subject = actor.require_user()
        snapshot = None if subject.is_bot_owner else await self._snapshot(subject, uow)
        unrestricted = subject.is_bot_owner and subject.credential_scopes is None
        now = Instant.now()
        held = (
            frozenset()
            if unrestricted
            else self._evaluate(subject, self._catalogue, snapshot.rules if snapshot else (), now=now).allowed_nodes
        )
        return replace(
            subject,
            capabilities=held,
            is_bot_owner=unrestricted,
            highest_permission_rank=MAX_ROLE_RANK + 1 if snapshot is None else snapshot.highest_rank(now),
        )

    def _evaluate(
        self,
        subject: Actor | RolePermissionSubject,
        nodes: Iterable[PermissionNode | str],
        rules: tuple[Rule, ...],
        *,
        now: Instant,
        mode: CheckMode = "all",
    ) -> PermissionCheck:
        scopes = subject.credential_scopes if isinstance(subject, UserActor | ServiceActor) else None
        patterns = tuple(Pattern.parse(raw) for raw in scopes) if scopes is not None else None
        authority = subject if isinstance(subject, UserActor | RolePermissionSubject) else None
        decisions: list[Decision] = []
        for node in nodes:
            permission = self._catalogue[node] if isinstance(node, str) else node
            within_scope = patterns is None or any(pattern.matches(permission) for pattern in patterns)
            if isinstance(subject, ServiceActor) or not within_scope:
                decisions.append(
                    Decision(permission.name, allowed=patterns is not None and within_scope, reason=Reason.CREDENTIAL)
                )
            else:
                decisions.append(resolve(permission, authority, rules, catalogue=self._catalogue, now=now))
        return PermissionCheck(tuple(decisions), mode=mode)

    async def require(
        self,
        subject: Actor | RolePermissionSubject,
        *nodes: PermissionNode | str,
        uow: PermissionUnitOfWork | None = None,
        mode: CheckMode = "all",
    ) -> None:
        """Enforce the same check and raise the shared explanatory ACL error on denial."""
        require_check(await self.check(subject, *nodes, uow=uow, mode=mode))

    async def _rules_for(self, subject: PermissionSubject, *, uow: PermissionUnitOfWork | None) -> tuple[Rule, ...]:
        if subject.is_bot_owner:
            return ()
        cache = self._cache if uow is None else None
        key = cache_key(subject)
        if cache is not None and (cached := cache.get(key)) is not None:
            return cached
        async with self._uow_factory() if uow is None else nullcontext(uow) as scope:
            snapshot = await self._snapshot(subject, scope)
        if cache is not None:
            cache.put(key, snapshot.rules, epoch=snapshot.epoch)
        return snapshot.rules

    async def _snapshot(self, subject: PermissionSubject, uow: PermissionUnitOfWork) -> PermissionRuleSnapshot:
        records = await uow.permissions.load_for_subject(subject)
        if records.subject != subject:
            message = "Permission inputs belong to a different identity or context"
            raise InvalidStateError(message)
        return PermissionRuleSnapshot(records, catalogue=self._catalogue)
