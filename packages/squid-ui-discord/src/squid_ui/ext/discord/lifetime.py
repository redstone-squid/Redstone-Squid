"""The ownership tree for installed scopes and live presentations.

A presentation has one parent. Session membership and screen results refer to this
same tree instead of owning additional cleanup graphs. Nodes remain attached until
shutdown callbacks settle, so closing a parent also joins children already closing.
"""

import weakref
from collections.abc import Iterator
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar

import anyio

import discord
from discord.ext import commands
from squid_reactivity.transactions import current_transaction
from squid_ui.errors import FailureCollector, SquidUiError

if TYPE_CHECKING:
    from squid_ui.ext.discord.facade import Scope
    from squid_ui.ext.discord.messages.root import AnyMessageRoot
    from squid_ui.ext.discord.runtime import DiscordUIRuntime
    from squid_ui.ext.discord.sessions import Session, SessionManager


class CloseReason(StrEnum):
    """The cause accepted with root closure, independent of a screen's result.

    FAILURE means a service failure initiated closure. Cleanup failures are
    reported by wait() and do not replace the original reason.
    """

    CLOSED = "closed"
    TIMEOUT = "timeout"
    PARENT_CLOSED = "parent_closed"
    SCOPE_CLOSED = "scope_closed"
    REPLACED = "replaced"
    SHUTDOWN = "shutdown"
    FAILURE = "failure"

    @property
    def expired(self) -> bool:
        """Whether the message went idle or the bot stopped, so its reader may want to pick it up again."""
        return self in (CloseReason.TIMEOUT, CloseReason.SHUTDOWN)


class DiscordUIRuntimeMissing(SquidUiError, LookupError):
    """Nothing was installed on the client this source names.

    A wiring bug rather than a runtime condition: every reachable path from a click runs
    through a client the host built, so the answer is to call :func:`install` at
    construction, not to guard each call site.
    """


class Lifetime:
    installations: ClassVar[weakref.WeakKeyDictionary[Any, DiscordUIRuntime[Any]]] = weakref.WeakKeyDictionary()

    @classmethod
    def runtime_for(cls, source: object) -> DiscordUIRuntime[Any]:
        """Locate the installed lifetime owner without importing runtime construction."""
        candidates: list[object] = [source]
        match source:
            case discord.Interaction():
                candidates.append(source.client)
            case commands.Context():
                candidates.append(source.bot)
            case discord.Message():
                # discord.py exposes the client of a fetched message through its state.
                candidates.append(source._state._get_client())
            case _:
                # Structural Replyable adapters and gateway-free harnesses carry
                # their client explicitly; this is their one ownership boundary.
                candidates.extend(getattr(source, name, None) for name in ("client", "bot"))
        for candidate in candidates:
            try:
                runtime = cls.installations.get(candidate)
            except TypeError:
                continue
            if runtime is not None:
                return runtime
        message = (
            f"no layout host is installed on this {type(source).__name__}; call sd.install(client) once at startup"
        )
        raise DiscordUIRuntimeMissing(message)

    def __init__(self, *, root: AnyMessageRoot | None = None, scope: Scope[Any, Any] | None = None) -> None:
        self.root = root
        self.scope = scope
        # A runtime mount can be unscoped and not yet delivered. Remember
        # where it belongs without keeping the runtime alive.
        self.mount_manager: weakref.ReferenceType[SessionManager] | None = None
        # A child presentation may be attached to a session or open its own.
        self.session: Session | None = None
        self.parent: Lifetime | None = None
        self.children: dict[Lifetime, None] = {}
        self.closing = False

    @property
    def closed(self) -> bool:
        node: Lifetime | None = self
        while node is not None:
            if node.closing or (node.root is not None and node.root.finished):
                return True
            node = node.parent
        return False

    def scope_owner(self) -> Scope[Any, Any] | None:
        node: Lifetime | None = self
        while node is not None:
            if node.scope is not None:
                return node.scope
            node = node.parent
        return None

    def check_manager(self, manager: SessionManager) -> None:
        """Reject foreign mounts and in-flight session claims before dispatch."""
        if (self.mount_manager is not None and self.mount_manager() is not manager) or (
            self.session is not None and self.session._manager is not manager
        ):
            message = "the component belongs to a different Discord runtime"
            raise ValueError(message)

    def adopt(self, child: Lifetime) -> None:
        """Assign ownership, allowing a scope-owned presentation to become a child."""
        self.check_adoption(child)
        if child.parent is self:
            return
        child.detach()
        child.parent = self
        self.children[child] = None

    def check_adoption(self, child: Lifetime) -> None:
        """Validate an ownership transfer before delivery or registration can have effects."""
        if self.closed or child.closed:
            message = "cannot attach to a closed lifetime"
            raise RuntimeError(message)
        if child.parent is self:
            return
        node: Lifetime | None = self
        while node is not None:
            if node is child:
                message = "presentation ownership cannot contain a cycle"
                raise ValueError(message)
            node = node.parent
        old = child.parent
        if old is not None:
            if old.root is not None:
                message = "presentation already has a different parent"
                raise ValueError(message)
            if child.scope_owner() is not None and child.scope_owner() is not self.scope_owner():
                message = "presentation cannot move between application scopes"
                raise ValueError(message)

    def detach(self) -> None:
        if self.parent is not None:
            parent, self.parent = self.parent, None
            del parent.children[self]
            if parent.scope is not None and parent.closing and not parent.children:
                parent.detach()

    def roots(self) -> Iterator[AnyMessageRoot]:
        for child in tuple(self.children):
            if child.root is not None:
                yield child.root
            yield from child.roots()

    def start_close(self) -> tuple[AnyMessageRoot, ...]:
        """Freeze this owner and its scopes, stopping at roots that own their own shutdown."""
        owners: list[Lifetime] = [self]
        roots: list[AnyMessageRoot] = []
        for owner in owners:
            for child in owner.children:
                if child.root is None:
                    owners.append(child)
                else:
                    roots.append(child.root)

        if self.root is None:
            if current_transaction() is not None:
                message = "cannot close a Discord UI owner inside a transaction"
                raise RuntimeError(message)
            for root in roots:
                root._check_shutdown_wait()

        for owner in owners:
            owner.closing = True
            # Nonempty scopes detach when their last root settles, even if the
            # caller stops waiting. Another close can still join those roots.
            if owner.scope is not None and not owner.children:
                owner.detach()
        return tuple(roots)

    @staticmethod
    async def finish_roots(roots: tuple[AnyMessageRoot, ...], *, reason: CloseReason, disable: bool = True) -> None:
        """Transfer all roots to host cleanup before joining any of them."""
        failures = FailureCollector("owned presentation shutdown failed")
        with anyio.CancelScope(shield=True):
            for root in roots:
                if not root.finished:
                    with failures:
                        await root.finish(disable=disable, wait=False, reason=reason)
        for root in roots:
            if root.finished:
                with failures:
                    await root.wait()
        failures.raise_group()
