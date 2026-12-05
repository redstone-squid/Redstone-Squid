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
from squid_ui.content.text import resolve_text
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.slack import scene
from squid_ui.ext.slack._forms import SlackFormRenderer
from squid_ui.ext.slack.audit import BlockAudit, InvalidShape, LimitExceeded, Problem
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
from squid_ui.planning.realizations import Realization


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

    def adapt(self, offer: RealizationOffer[Any, Any, Realization]) -> RealizationOffer[Any, Any, Realization]:
        """Adjust one discovered offer for this surface."""
        return offer

    def form_inputs(
        self, form: FormBinding[Any], path: str, context: PlanningContext
    ) -> tuple[scene.SlackBlock, ...] | None:
        """Input blocks for a form shown inline, or None when the surface opens forms in a modal."""
        return None

    @abstractmethod
    def body(self, blocks: tuple[scene.SlackBlock, ...], texts: Sequence[str], context: PlanningContext) -> BodyT:
        """Assemble planned blocks and their accessible text into this surface's body."""

    def frame_problems(self, body: BodyT) -> list[Problem]:
        """Problems in the body outside its blocks' own limits, such as forbidden block types."""
        problems: list[Problem] = []
        if any(isinstance(block, self.excluded_blocks) for block in body.blocks):
            problems.append(InvalidShape(f"Slack {self.name} cannot contain {self.excluded_names} blocks"))
        return problems

    def audit(self, body: BodyT) -> list[Problem]:
        """Every Block Kit problem in a complete body."""
        problems = self.frame_problems(body)
        if len(body.blocks) > self.limits.blocks:
            problems.append(LimitExceeded(f"{self.name}.blocks", len(body.blocks), self.limits.blocks))
        return [*problems, *BlockAudit(self.limits).blocks(body.blocks)]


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
        self, blocks: tuple[scene.SlackBlock, ...], texts: Sequence[str], context: PlanningContext
    ) -> scene.SlackMessage:
        return scene.SlackMessage("\n".join(texts), blocks)

    @override
    def frame_problems(self, body: scene.SlackMessage) -> list[Problem]:
        problems = SlackSurface.frame_problems(self, body)
        if len(body.text) > self.limits.fallback_text:
            problems.append(LimitExceeded("fallback.text", len(body.text), self.limits.fallback_text))
        return problems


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
        self, blocks: tuple[scene.SlackBlock, ...], texts: Sequence[str], context: PlanningContext
    ) -> scene.SlackHomeView:
        return scene.SlackHomeView(blocks)


@dataclass(frozen=True, slots=True)
class ModalSurface(SlackSurface[scene.SlackModalView]):
    """A modal view that presents one form trigger's form as input blocks.

    The trigger's key becomes the view's callback ID, its form title the view title,
    and its label the submit button. A modal cannot page, so paged regions are not
    offered, and form triggers render as inputs rather than buttons that open a form.
    """

    name: ClassVar[str] = "modal"
    excluded_blocks: ClassVar[tuple[type, ...]] = (scene.SlackCard, scene.SlackCarousel, scene.SlackTable)
    excluded_names: ClassVar[str] = "table, card, or carousel"
    modal_limits: SlackModalLimits = SLACK_MODAL_LIMITS
    trigger: sem.FormTrigger | None = None
    """The form this modal presents. Planning needs it; auditing a drawn view does not."""

    @property
    @override
    def limits(self) -> SlackModalLimits:
        return self.modal_limits

    @override
    def admits(self, value: object) -> bool:
        return not isinstance(value, sem.Paginated | adaptations.Paged)

    @override
    def adapt(self, offer: RealizationOffer[Any, Any, Realization]) -> RealizationOffer[Any, Any, Realization]:
        # The modal's submission is the form's; there is no button press to bind.
        return replace(offer, binding=None) if offer.form is not None else offer

    @override
    def form_inputs(self, form: FormBinding[Any], path: str, context: PlanningContext) -> tuple[scene.SlackBlock, ...]:
        return SlackFormRenderer(self.limits, context.localization).blocks(form, path)

    @override
    def body(
        self, blocks: tuple[scene.SlackBlock, ...], texts: Sequence[str], context: PlanningContext
    ) -> scene.SlackModalView:
        def plain(value: str) -> scene.SlackText:
            return scene.SlackText(value, scene.SlackTextKind.PLAIN, emoji=True, verbatim=None)

        if (trigger := self.trigger) is None:
            message = "planning a Slack modal needs the form trigger it presents"
            raise LayoutInvariantError(message)
        localization = context.localization
        return scene.SlackModalView(
            trigger.key,
            plain(resolve_text(trigger.spec.title, localization).content),
            plain(resolve_text(trigger.label, localization).content),
            plain(resolve_text(context.chrome.cancel, localization).content),
            blocks,
        )

    @override
    def frame_problems(self, body: scene.SlackModalView) -> list[Problem]:
        problems = SlackSurface.frame_problems(self, body)
        limits = self.limits
        for name, value, capacity in (
            ("modal.callback_id", body.callback_id, limits.callback_id),
            ("modal.title", body.title.content, limits.title),
            ("modal.submit", body.submit.content, limits.submit),
            ("modal.close", body.close.content, limits.close),
        ):
            if len(value) > capacity:
                problems.append(LimitExceeded(name, len(value), capacity))
        return problems
