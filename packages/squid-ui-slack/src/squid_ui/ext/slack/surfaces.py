"""The three Block Kit surfaces Slack composition can fill: message, App Home, and modal.

A surface owns what differs between them: its limits, which content it admits,
how planned blocks become its body, and the checks that body must pass beyond
the per-block audit. Composition, validation, and the renderers all ask the
surface, so each rule is written once.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, ClassVar, override

from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.slack import scene
from squid_ui.ext.slack._forms import SlackFormRenderer
from squid_ui.ext.slack.audit import BlockAudit, Problem
from squid_ui.ext.slack.limits import (
    SLACK_HOME_LIMITS,
    SLACK_MESSAGE_LIMITS,
    SLACK_MODAL_LIMITS,
    SlackHomeLimits,
    SlackLimits,
    SlackMessageLimits,
    SlackModalLimits,
)
from squid_ui.interactions.forms import FormBinding
from squid_ui.planning.composition import PlanningContext, RealizationOffer
from squid_ui.planning.realizations import ControlRealization, Realization


class SlackSurface[BodyT: scene.SlackBody](ABC):
    """One Block Kit surface's rules, shared by planning and drawing."""

    name: ClassVar[str]
    excluded_blocks: ClassVar[tuple[type, ...]]
    """Block types Slack rejects on this surface."""
    excluded_names: ClassVar[str]

    @property
    @abstractmethod
    def limits(self) -> SlackLimits: ...

    def admits(self, value: object) -> bool:
        """Whether composition may offer realizations for this semantic value."""
        return True

    def adapt(self, offer: RealizationOffer[Any, Realization]) -> RealizationOffer[Any, Realization]:
        """Adjust one discovered offer for this surface."""
        return offer

    def form_inputs(
        self, form: FormBinding[Any], path: str, context: PlanningContext
    ) -> tuple[scene.SlackBlock, ...] | None:
        """Input blocks for a form shown inline, or None when the surface opens forms in a modal."""
        return None

    @abstractmethod
    def body(
        self,
        blocks: tuple[scene.SlackBlock, ...],
        texts: Sequence[str],
        context: PlanningContext,
        trigger: RealizationOffer[Any, Realization] | None,
    ) -> BodyT:
        """Assemble planned blocks and their accessible text into this surface's body."""

    def frame_audit(self, body: BodyT) -> BlockAudit:
        """Check surface fields and forbidden blocks, leaving each block to its own offer."""
        limits = self.limits
        audit = BlockAudit(limits)
        # Reject empty candidates while the planner can still choose a different offer.
        if not body.blocks and not (isinstance(body, scene.SlackMessage) and body.text):
            audit.shape(
                "Slack message requires fallback text or blocks"
                if isinstance(body, scene.SlackMessage)
                else f"Slack {self.name} needs at least one block"
            )
        if any(isinstance(block, self.excluded_blocks) for block in body.blocks):
            audit.shape(f"Slack {self.name} cannot contain {self.excluded_names} blocks")
        ids = [
            block.block_id
            for block in body.blocks
            if isinstance(block, scene.SlackInput | scene.SlackActions) and block.block_id is not None
        ]
        if len(set(ids)) != len(ids):
            audit.shape("Slack block IDs must be unique within a surface")
        if isinstance(body, scene.SlackHomeView | scene.SlackModalView):
            assert isinstance(limits, SlackHomeLimits | SlackModalLimits)
            if body.callback_id is not None:
                audit.length(f"{self.name}.callback_id", body.callback_id, limits.callback_id)
            if body.private_metadata is not None:
                audit.length(f"{self.name}.private_metadata", body.private_metadata, limits.private_metadata)
        return audit

    def audit(self, body: BodyT) -> list[Problem]:
        """Every Block Kit problem in a complete body."""
        audit = self.frame_audit(body)
        audit.count(f"{self.name}.blocks", len(body.blocks), self.limits.blocks)
        return audit.blocks(body.blocks)


@dataclass(frozen=True, slots=True)
class MessageSurface(SlackSurface[scene.SlackMessage]):
    """A chat message: blocks plus fallback text joined from every block's text."""

    name: ClassVar[str] = "message"
    excluded_blocks: ClassVar[tuple[type, ...]] = (scene.SlackAlert, scene.SlackInput)
    excluded_names: ClassVar[str] = "input or alert"
    message_limits: SlackMessageLimits = SLACK_MESSAGE_LIMITS

    @property
    @override
    def limits(self) -> SlackMessageLimits:
        return self.message_limits

    @override
    def body(
        self,
        blocks: tuple[scene.SlackBlock, ...],
        texts: Sequence[str],
        context: PlanningContext,
        trigger: RealizationOffer[Any, Realization] | None,
    ) -> scene.SlackMessage:
        return scene.SlackMessage(
            "\n".join(texts),
            blocks,
            asset_url_limit=self.limits.components.url,
            fallback_text_limit=self.limits.fallback_text,
        )

    @override
    def frame_audit(self, body: scene.SlackMessage) -> BlockAudit:
        audit = SlackSurface.frame_audit(self, body)
        audit.length("fallback.text", body.text, min(self.limits.fallback_text, body.fallback_text_limit))
        table_text = sum(block.text_length for block in body.blocks if isinstance(block, scene.SlackTable))
        audit.count("message.table_text", table_text, self.limits.components.table_text)
        return audit


@dataclass(frozen=True, slots=True)
class HomeSurface(SlackSurface[scene.SlackHomeView]):
    """A user's App Home tab."""

    name: ClassVar[str] = "home"
    excluded_blocks: ClassVar[tuple[type, ...]] = (scene.SlackAlert, scene.SlackInput)
    excluded_names: ClassVar[str] = "input or alert"
    home_limits: SlackHomeLimits = SLACK_HOME_LIMITS

    @property
    @override
    def limits(self) -> SlackHomeLimits:
        return self.home_limits

    @override
    def body(
        self,
        blocks: tuple[scene.SlackBlock, ...],
        texts: Sequence[str],
        context: PlanningContext,
        trigger: RealizationOffer[Any, Realization] | None,
    ) -> scene.SlackHomeView:
        return scene.SlackHomeView(blocks, asset_url_limit=self.limits.components.url)


@dataclass(frozen=True, slots=True)
class ModalSurface(SlackSurface[scene.SlackModalView]):
    """A modal view that presents one form trigger's form as input blocks.

    The resolved form key becomes the view's callback ID. A modal cannot page,
    so all content must fit alongside the form.
    """

    name: ClassVar[str] = "modal"
    excluded_blocks: ClassVar[tuple[type, ...]] = (scene.SlackCard, scene.SlackCarousel, scene.SlackTable)
    excluded_names: ClassVar[str] = "table, card, or carousel"
    modal_limits: SlackModalLimits = SLACK_MODAL_LIMITS

    @property
    @override
    def limits(self) -> SlackModalLimits:
        return self.modal_limits

    @override
    def admits(self, value: object) -> bool:
        return not isinstance(value, sem.Paginated | adaptations.Paged)

    @override
    def adapt(self, offer: RealizationOffer[Any, Realization]) -> RealizationOffer[Any, Realization]:
        # Lists and selectors can introduce implicit page regions. A modal has
        # no host navigation, so require a complete offer or an authored fallback.
        if offer.region is not None:
            offer = replace(offer, region=None, fragments=None)
        return replace(offer, binding=None) if offer.form is not None else offer

    @override
    def form_inputs(self, form: FormBinding[Any], path: str, context: PlanningContext) -> tuple[scene.SlackBlock, ...]:
        return SlackFormRenderer(self.limits, context.localization, context.chrome).blocks(form, path)

    @override
    def body(
        self,
        blocks: tuple[scene.SlackBlock, ...],
        texts: Sequence[str],
        context: PlanningContext,
        trigger: RealizationOffer[Any, Realization] | None,
    ) -> scene.SlackModalView:
        if trigger is None or trigger.form is None or not isinstance(trigger.payload, ControlRealization):
            message = "planning a Slack modal needs the form binding it presents"
            raise LayoutInvariantError(message)
        form = trigger.form
        renderer = SlackFormRenderer(self.limits, context.localization, context.chrome)
        return scene.SlackModalView(
            form.key,
            renderer.plain(form.spec.title, limit=self.limits.title),
            renderer.plain(form.label, emoji=trigger.payload.emoji, limit=self.limits.submit),
            renderer.plain(context.chrome.cancel, limit=self.limits.close),
            blocks,
            asset_url_limit=self.limits.components.url,
        )

    @override
    def frame_audit(self, body: scene.SlackModalView) -> BlockAudit:
        audit = SlackSurface.frame_audit(self, body)
        limits = self.limits
        audit.plain("modal.title", body.title, limits.title)
        audit.plain("modal.submit", body.submit, limits.submit)
        audit.plain("modal.close", body.close, limits.close)
        return audit
