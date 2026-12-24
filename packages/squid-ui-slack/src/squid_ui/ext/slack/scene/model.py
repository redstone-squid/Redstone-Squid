"""Describe a planned Slack message, modal, or App Home view for rendering.

Each body contains Block Kit blocks, which in turn contain text and interactive
elements. Actions and assets are references into PlanResult; these records contain
no callbacks or file bytes. The Slack renderer converts them to API request objects.
Planning and schema validation check most target limits, rather than these constructors.
"""

import math
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Annotated, ClassVar

from pydantic import Field

from squid_ui.content.entity import ConversationType
from squid_ui.ext.slack.limits import SLACK_COMPONENT_LIMITS, SLACK_MESSAGE_LIMITS
from squid_ui.scene.model import ActionMode, Asset, Body, SceneNode


class SlackTextKind(StrEnum):
    """One Slack text-object representation."""

    PLAIN = "plain_text"
    MARKDOWN = "mrkdwn"


@dataclass(frozen=True, slots=True)
class SlackText(SceneNode):
    """Text resolved for one Slack text object."""

    content: str
    kind: SlackTextKind = SlackTextKind.MARKDOWN
    emoji: Annotated[bool, Field(strict=True)] | None = None
    verbatim: Annotated[bool, Field(strict=True)] | None = True


@dataclass(frozen=True, slots=True)
class SlackDate(SceneNode):
    """An instant Slack shows in each reader's timezone, using its date tokens."""

    timestamp: Annotated[int, Field(strict=True)]
    format: str


@dataclass(frozen=True, slots=True)
class SlackSpan(SceneNode):
    """A run of rich text that shares one style and link. Its content needs no escaping.

    With a date, the content is what Slack shows if it cannot format the instant.
    """

    content: str
    bold: Annotated[bool, Field(strict=True)] = False
    italic: Annotated[bool, Field(strict=True)] = False
    underline: Annotated[bool, Field(strict=True)] = False
    strike: Annotated[bool, Field(strict=True)] = False
    code: Annotated[bool, Field(strict=True)] = False
    url: Annotated[str, Field(max_length=3000)] | None = None
    date: SlackDate | None = None


@dataclass(frozen=True, slots=True)
class SlackOption(SceneNode):
    """One static-select, radio, or checkbox option."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("label", "description")

    label: SlackText
    value: Annotated[str, Field(max_length=150)]
    description: SlackText | None = None


class SlackButtonStyle(StrEnum):
    """Styles Slack accepts on button elements."""

    DEFAULT = "default"
    PRIMARY = "primary"
    DANGER = "danger"


@dataclass(frozen=True, slots=True)
class SlackActionRef(SceneNode):
    """Reference to one planned action binding."""

    action: Annotated[str, Field(max_length=255)]
    mode: ActionMode = ActionMode.EXCLUSIVE


@dataclass(frozen=True, slots=True)
class SlackRouteRef(SceneNode):
    """Reference to one host-owned stateless route."""

    route_id: Annotated[str, Field(max_length=255)]


@dataclass(frozen=True, slots=True)
class SlackButton(SceneNode):
    """A button with exactly one destination: action, route, URL, or delivery asset."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("label",)

    label: SlackText
    action: SlackActionRef | None = None
    route: SlackRouteRef | None = None
    url: Annotated[str, Field(max_length=3000)] | None = None
    asset: Asset | None = None
    value: Annotated[str, Field(max_length=2000)] | None = None
    style: SlackButtonStyle = SlackButtonStyle.DEFAULT

    def __post_init__(self) -> None:
        destinations = sum(value is not None for value in (self.action, self.route, self.url, self.asset))
        if destinations != 1:
            message = "Slack buttons require exactly one action, route, URL, or asset"
            raise ValueError(message)


class SlackSelectKind(StrEnum):
    """Native selector families exposed by Block Kit."""

    STATIC = "static"
    USERS = "users"
    CONVERSATIONS = "conversations"


@dataclass(frozen=True, slots=True)
class SlackSelect(SceneNode):
    """Let a reader choose declared options, Slack users, or Slack conversations.

    Exactly one action binding, route, or form action ID identifies where the selection
    goes. A form action ID identifies the field whose value is submitted with the form.
    Static options are allowed only for `STATIC`; conversation filters only for
    `CONVERSATIONS`. Other count and length limits are checked outside this model.
    """

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("placeholder", "options")

    action: SlackActionRef | None = None
    route: SlackRouteRef | None = None
    action_id: Annotated[str, Field(max_length=255)] | None = None
    kind: SlackSelectKind = SlackSelectKind.STATIC
    placeholder: SlackText | None = None
    options: Annotated[tuple[SlackOption, ...], Field(max_length=100)] = ()
    initial_values: tuple[str, ...] = ()
    conversation_types: tuple[ConversationType, ...] = ()
    minimum: Annotated[int, Field(ge=0, strict=True)] = 1
    maximum: Annotated[int, Field(ge=1, strict=True)] = 1

    def __post_init__(self) -> None:
        sources = sum(value is not None for value in (self.action, self.route, self.action_id))
        if sources != 1:
            message = "Slack selectors require exactly one action, route, or form action id"
            raise ValueError(message)
        if self.kind is not SlackSelectKind.STATIC and self.options:
            message = "native Slack selectors cannot carry static options"
            raise ValueError(message)
        if self.kind is not SlackSelectKind.CONVERSATIONS and self.conversation_types:
            message = "conversation_types is only valid for Slack conversation selectors"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class SlackTextInput(SceneNode):
    """A plain-text input used inside a Slack modal."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("placeholder",)

    action_id: Annotated[str, Field(max_length=255)]
    initial_value: str | None = None
    placeholder: SlackText | None = None
    multiline: Annotated[bool, Field(strict=True)] = False
    minimum_length: Annotated[int, Field(ge=0, strict=True)] | None = None
    maximum_length: Annotated[int, Field(ge=0, strict=True)] | None = None


@dataclass(frozen=True, slots=True)
class SlackNumberInput(SceneNode):
    """A numeric input used inside a Slack modal."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("placeholder",)

    action_id: Annotated[str, Field(max_length=255)]
    initial_value: str | None = None
    decimal_allowed: Annotated[bool, Field(strict=True)] = False
    minimum: str | None = None
    maximum: str | None = None
    placeholder: SlackText | None = None

    @property
    def valid_initial_value(self) -> bool:
        """Whether the initial answer can be edited in a number input."""
        if self.initial_value is None:
            return True
        # Python accepts separators, Unicode digits and whitespace in numeric
        # literals. Preserve such input as editable text on a form retry.
        value = self.initial_value
        if not value.isascii() or "_" in value or value != value.strip():
            return False
        try:
            if self.decimal_allowed:
                return math.isfinite(float(value))
            int(value)
        except ValueError:
            return False
        return True


@dataclass(frozen=True, slots=True)
class SlackDatePicker(SceneNode):
    """A calendar-date input used inside a Slack modal."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("placeholder",)

    action_id: Annotated[str, Field(max_length=255)]
    initial_date: str | None = None
    placeholder: SlackText | None = None


@dataclass(frozen=True, slots=True)
class SlackTimePicker(SceneNode):
    """A local-time input used inside a Slack modal."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("placeholder",)

    action_id: Annotated[str, Field(max_length=255)]
    initial_time: str | None = None
    placeholder: SlackText | None = None


@dataclass(frozen=True, slots=True)
class SlackCheckboxes(SceneNode):
    """A checkbox group used inside a Slack modal."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("options",)

    action_id: Annotated[str, Field(max_length=255)]
    options: Annotated[tuple[SlackOption, ...], Field(max_length=10)]
    initial_values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SlackRadioButtons(SceneNode):
    """A radio group used inside a Slack modal."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("options",)

    action_id: Annotated[str, Field(max_length=255)]
    options: Annotated[tuple[SlackOption, ...], Field(max_length=10)]
    initial_value: str | None = None


type SlackElement = (
    SlackButton
    | SlackSelect
    | SlackTextInput
    | SlackNumberInput
    | SlackDatePicker
    | SlackTimePicker
    | SlackCheckboxes
    | SlackRadioButtons
)
type SlackInputElement = (
    SlackSelect
    | SlackTextInput
    | SlackNumberInput
    | SlackDatePicker
    | SlackTimePicker
    | SlackCheckboxes
    | SlackRadioButtons
)


@dataclass(frozen=True, slots=True)
class SlackSection(SceneNode):
    """A section block with optional fields and accessory."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("text", "fields", "accessory")

    text: SlackText | None = None
    fields: Annotated[tuple[SlackText, ...], Field(max_length=10)] = ()
    accessory: SlackElement | None = None


class SlackRichTextShape(StrEnum):
    """How a rich text block sets its text apart."""

    SECTION = "section"
    QUOTE = "quote"
    PREFORMATTED = "preformatted"


@dataclass(frozen=True, slots=True)
class SlackRichText(SceneNode):
    """Formatted text. Unlike mrkdwn, literal punctuation can never become markup."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("spans",)

    spans: tuple[SlackSpan, ...]
    shape: SlackRichTextShape = SlackRichTextShape.SECTION


@dataclass(frozen=True, slots=True)
class SlackHeader(SceneNode):
    """A plain-text header block."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("text",)

    text: SlackText


@dataclass(frozen=True, slots=True)
class SlackContext(SceneNode):
    """A context block containing text snippets."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("elements",)

    elements: Annotated[tuple[SlackText, ...], Field(max_length=10)]


@dataclass(frozen=True, slots=True)
class SlackDivider(SceneNode):
    """A visual divider block."""


@dataclass(frozen=True, slots=True)
class SlackImage(SceneNode):
    """An image block with alternative text."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("title",)

    image_url: Annotated[str, Field(max_length=3000)]
    alt_text: Annotated[str, Field(max_length=2000)]
    title: SlackText | None = None


@dataclass(frozen=True, slots=True)
class SlackActions(SceneNode):
    """One row of Slack interactive elements."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("elements",)

    elements: Annotated[tuple[SlackButton | SlackSelect, ...], Field(max_length=25)]
    block_id: Annotated[str, Field(max_length=255)] | None = None


@dataclass(frozen=True, slots=True)
class SlackInput(SceneNode):
    """One labelled modal field with stable block and action identifiers."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("label", "element", "hint")

    block_id: Annotated[str, Field(max_length=255)]
    label: SlackText
    element: SlackInputElement
    optional: Annotated[bool, Field(strict=True)] = False
    hint: SlackText | None = None


@dataclass(frozen=True, slots=True)
class SlackTable(SceneNode):
    """A table of plain-text cells rendered as raw_text."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("rows",)

    rows: Annotated[tuple[Annotated[tuple[SlackText, ...], Field(max_length=20)], ...], Field(max_length=100)]

    @property
    def text_length(self) -> int:
        return sum(len(cell.content) for row in self.rows for cell in row)


@dataclass(frozen=True, slots=True)
class SlackCard(SceneNode):
    """A Slack card with optional title, description, image, and button actions."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("title", "description", "actions")

    title: SlackText | None = None
    description: SlackText | None = None
    image_url: Annotated[str, Field(max_length=3000)] | None = None
    actions: tuple[SlackButton, ...] = ()


@dataclass(frozen=True, slots=True)
class SlackCarousel(SceneNode):
    """A carousel block containing up to ten cards."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("cards",)

    cards: Annotated[tuple[SlackCard, ...], Field(max_length=10)]


class SlackAlertStyle(StrEnum):
    """Visual tones supported by Slack alert blocks."""

    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class SlackAlert(SceneNode):
    """A modal alert rendered as one text object. Both lines must use the same formatting."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("title", "text")

    title: SlackText
    text: SlackText | None = None
    style: SlackAlertStyle = SlackAlertStyle.INFO

    @property
    def message(self) -> SlackText:
        if self.text is None:
            return self.title
        return replace(self.title, content=f"{self.title.content}\n{self.text.content}")


type SlackBlock = (
    SlackSection
    | SlackRichText
    | SlackHeader
    | SlackContext
    | SlackDivider
    | SlackImage
    | SlackActions
    | SlackInput
    | SlackTable
    | SlackCard
    | SlackCarousel
    | SlackAlert
)


# Asset destinations are supplied at draw time, after the planner's limits
# have gone out of scope. Preserve the relevant caps across the scene codec.
_LengthLimit = Annotated[int, Field(ge=0, strict=True)]


@dataclass(frozen=True, slots=True)
class SlackMessage(Body):
    """A Block Kit message plus its screen-reader fallback text."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("blocks",)

    KIND = "slack_message"

    text: Annotated[str, Field(max_length=40000)]
    blocks: Annotated[tuple[SlackBlock, ...], Field(max_length=50)] = ()
    asset_url_limit: _LengthLimit = SLACK_COMPONENT_LIMITS.url
    fallback_text_limit: _LengthLimit = SLACK_MESSAGE_LIMITS.fallback_text


@dataclass(frozen=True, slots=True)
class SlackModalView(Body):
    """A complete Slack modal view."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("title", "blocks", "close", "submit")

    KIND = "slack_modal"

    callback_id: Annotated[str, Field(max_length=255)]
    title: SlackText
    submit: SlackText
    close: SlackText
    blocks: Annotated[tuple[SlackBlock, ...], Field(max_length=100)] = ()
    private_metadata: Annotated[str, Field(max_length=3000)] | None = None
    asset_url_limit: _LengthLimit = SLACK_COMPONENT_LIMITS.url


@dataclass(frozen=True, slots=True)
class SlackHomeView(Body):
    """A complete Slack App Home view."""

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("blocks",)

    KIND = "slack_home"

    blocks: Annotated[tuple[SlackBlock, ...], Field(max_length=100)] = ()
    callback_id: Annotated[str, Field(max_length=255)] | None = None
    private_metadata: Annotated[str, Field(max_length=3000)] | None = None
    asset_url_limit: _LengthLimit = SLACK_COMPONENT_LIMITS.url


type SlackBody = SlackMessage | SlackModalView | SlackHomeView


__all__ = [
    "SlackActionRef",
    "SlackActions",
    "SlackAlert",
    "SlackAlertStyle",
    "SlackBlock",
    "SlackBody",
    "SlackButton",
    "SlackButtonStyle",
    "SlackCard",
    "SlackCarousel",
    "SlackCheckboxes",
    "SlackContext",
    "SlackDate",
    "SlackDatePicker",
    "SlackDivider",
    "SlackElement",
    "SlackHeader",
    "SlackHomeView",
    "SlackImage",
    "SlackInput",
    "SlackInputElement",
    "SlackMessage",
    "SlackModalView",
    "SlackNumberInput",
    "SlackOption",
    "SlackRadioButtons",
    "SlackRichText",
    "SlackRichTextShape",
    "SlackRouteRef",
    "SlackSection",
    "SlackSelect",
    "SlackSelectKind",
    "SlackSpan",
    "SlackTable",
    "SlackText",
    "SlackTextInput",
    "SlackTextKind",
    "SlackTimePicker",
]
