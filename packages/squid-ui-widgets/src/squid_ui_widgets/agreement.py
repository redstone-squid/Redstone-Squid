"""Actor-keyed mounted agreement collection."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal, override

import squid_ui as ui
from squid_reactivity import state
from squid_ui.authoring.semantic import Action, ControlOverflow, DocumentLike, Emphasis, List, Status, Tone
from squid_ui.chrome import Chrome
from squid_ui.content.text import TextLike
from squid_ui.factories import action, bullet, bullets, stack, status
from squid_ui.factories import actions as build_actions
from squid_ui.interactions import PressEvent
from squid_ui.runtime.definition import Component
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import ContentLike, normalize_content, require_key


@dataclass(frozen=True, slots=True)
class AgreementParticipant:
    """One actor eligible to approve an agreement."""

    actor_id: str
    display: TextLike

    def __post_init__(self) -> None:
        if not self.actor_id:
            message = "agreement participant actor id must not be empty"
            raise ValueError(message)


type AgreementResolveHandler = Callable[[PressEvent, tuple[str, ...]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class AgreementView[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """The agreement's progress and its controls, for a `layout` that places them."""

    agreement: Agreement[RenderTargetT, ContextT]
    chrome: Chrome

    @property
    def resolved(self) -> bool:
        return self.agreement.resolved

    @property
    def approved(self) -> tuple[str, ...]:
        return self.agreement.approved

    def participants(self) -> List:
        """List each participant with a mark for whether they approved."""
        approved = frozenset(self.approved)
        return bullets(
            *(
                bullet(
                    self.chrome.agreement_participant("✓" if p.actor_id in approved else "○", p.display),
                    key=p.actor_id,
                )
                for p in self.agreement.participants
            ),
            key=f"{self.agreement.key}.participants",
        )

    def progress(self) -> Status:
        """Show approvals against the threshold, emphasised once resolved."""
        return status(
            self.chrome.approved_count(len(self.approved), self.agreement.required),
            tone=Tone.SUCCESS if self.resolved else Tone.INFO,
            emphasis=Emphasis.STRONG if self.resolved else Emphasis.NORMAL,
        )

    def approve(self) -> Action[ContextT] | None:
        """Build Approve, or None once resolved."""
        if self.resolved:
            return None
        return action(
            self.chrome.approve,
            self.agreement.approve,
            key=f"{self.agreement.key}.approve",
            tone=Tone.SUCCESS,
            emphasis=Emphasis.STRONG,
        )

    def withdraw(self) -> Action[ContextT] | None:
        """Build Withdraw, or None once resolved or when withdrawing is not allowed."""
        if self.resolved or not self.agreement.allow_withdraw:
            return None
        return action(
            self.chrome.withdraw,
            self.agreement.withdraw,
            key=f"{self.agreement.key}.withdraw",
            available=bool(self.approved),
        )

    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Place the prompt, participants, progress, then Approve and Withdraw."""
        approve, withdraw = self.approve(), self.withdraw()
        return stack(
            *self.agreement.prompt,
            self.participants(),
            self.progress(),
            build_actions(approve, withdraw, key=f"{self.agreement.key}.controls", overflow=ControlOverflow.WRAP)
            if approve or withdraw
            else None,
        )


type AgreementLayout[RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [AgreementView[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]
]


class Agreement[RenderTargetT: RenderTarget = RenderTarget, ContextT = object](Component[RenderTargetT, ContextT]):
    """Collect participant approvals in memory until the declared threshold is met.

    Each participant can approve once and optionally withdraw before resolution. The
    default threshold requires everyone; ``require`` can choose a smaller count.
    Participant IDs determine eligibility, separately from frontend access policies.

    ``resolved`` is set before ``on_resolve`` runs. These reactive writes participate in
    the frontend's transaction, so a callback failure can roll them back. Calling handlers
    directly without a transaction leaves the new state in place. Applications own
    persistence of the agreement's result. Pass `layout` to place the controls yourself.
    """

    approved: tuple[str, ...] = state(())
    resolved: bool = state(False)

    def __init__(
        self,
        prompt: ContentLike[RenderTargetT, ContextT],
        participants: Sequence[AgreementParticipant],
        *,
        key: str = "agreement",
        require: int | Literal["all"] = "all",
        allow_withdraw: bool = True,
        on_resolve: AgreementResolveHandler | None = None,
        layout: AgreementLayout[RenderTargetT, ContextT] | None = None,
    ) -> None:
        self.layout = layout
        self.key = require_key(key, name="Agreement.key")
        self.prompt = normalize_content(prompt, name="Agreement.prompt")
        self.participants = tuple(participants)
        if not self.participants:
            message = "Agreement needs at least one participant"
            raise ValueError(message)
        actor_ids = tuple(participant.actor_id for participant in self.participants)
        if len(set(actor_ids)) != len(actor_ids):
            message = "Agreement participant actor ids must be unique"
            raise ValueError(message)
        if require == "all":
            self.required = len(self.participants)
        elif isinstance(require, bool) or not 1 <= require <= len(self.participants):
            message = "Agreement require must be 'all' or a reachable positive threshold"
            raise ValueError(message)
        else:
            self.required = require
        self.allow_withdraw = allow_withdraw
        self.on_resolve = on_resolve

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        view = AgreementView(self, ui.use(ui.chrome.current, default=ui.chrome.default))
        return self.layout(view) if self.layout is not None else view.render()

    def _participant(self, actor_id: str) -> bool:
        """Return whether the actor belongs to this agreement."""
        return any(participant.actor_id == actor_id for participant in self.participants)

    async def approve(self, event: PressEvent) -> None:
        """Record one eligible approval and resolve at the threshold."""
        actor_id = event.actor.id
        if self.resolved or not self._participant(actor_id) or actor_id in self.approved:
            await event.acknowledge()
            return
        selected = {*self.approved, actor_id}
        approved = tuple(participant.actor_id for participant in self.participants if participant.actor_id in selected)
        self.approved = approved
        if len(approved) >= self.required:
            self.resolved = True
            if self.on_resolve is not None:
                await self.on_resolve(event, approved)

    async def withdraw(self, event: PressEvent) -> None:
        """Withdraw one eligible approval while the agreement is open."""
        actor_id = event.actor.id
        if self.resolved or not self.allow_withdraw or actor_id not in self.approved:
            await event.acknowledge()
            return
        self.approved = tuple(approved for approved in self.approved if approved != actor_id)


__all__ = ["Agreement", "AgreementLayout", "AgreementParticipant", "AgreementResolveHandler", "AgreementView"]
