"""Render resolved Slack scenes as validated SDK objects without sending them.

Each renderer checks the scene's target and the SDK profile, audits its Block Kit
surface, then builds SDK objects and invokes their validation. Layout choices belong
to planning; drawing preserves the selected blocks and action IDs. The application
owns delivery and the mapping from incoming actions to the plan's live bindings.

Asset URLs must already be published by the host. Resolution checks URL syntax,
not public reachability, and does not upload asset bytes.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from typing import TypedDict, override

from slack_sdk.errors import SlackObjectFormationError
from slack_sdk.models.blocks import (
    ActionsBlock,
    AlertBlock,
    Block,
    ButtonElement,
    CardBlock,
    CarouselBlock,
    CheckboxesElement,
    ContextBlock,
    ConversationFilter,
    ConversationMultiSelectElement,
    ConversationSelectElement,
    DatePickerElement,
    DividerBlock,
    HeaderBlock,
    ImageBlock,
    ImageElement,
    InputBlock,
    InputInteractiveElement,
    MarkdownTextObject,
    NumberInputElement,
    Option,
    PlainTextInputElement,
    PlainTextObject,
    RadioButtonsElement,
    RawTextObject,
    RichTextBlock,
    RichTextElement,
    RichTextElementParts,
    RichTextPreformattedElement,
    RichTextQuoteElement,
    RichTextSectionElement,
    SectionBlock,
    StaticMultiSelectElement,
    StaticSelectElement,
    TableBlock,
    TimePickerElement,
    UserMultiSelectElement,
    UserSelectElement,
)
from slack_sdk.models.views import View

from squid_ui.content.assets import StoredAsset, http_url
from squid_ui.content.entity import ConversationType
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.slack import scene
from squid_ui.ext.slack.adapter import (
    SLACK_SDK_ADAPTER,
    SlackAdapterCapability,
    SlackSdkProfile,
    require_slack_sdk_capability,
)
from squid_ui.ext.slack.audit import action_id
from squid_ui.ext.slack.limits import SLACK_COMPONENT_LIMITS
from squid_ui.ext.slack.surfaces import HomeSurface, MessageSurface, ModalSurface, SlackSurface
from squid_ui.planning.result import PlanResult
from squid_ui.planning.target import AssetResolver, Renderer


class MessagePayloadKwargs(TypedDict):
    """Keyword arguments emitted for a Slack message client method."""

    text: str
    blocks: list[Block]


@dataclass(frozen=True, slots=True)
class MessagePayload:
    """Screen-reader text and SDK blocks for one Slack message."""

    text: str
    blocks: tuple[Block, ...] = ()

    def to_kwargs(self) -> MessagePayloadKwargs:
        """Return message content kwargs; the caller supplies the channel and other delivery options."""
        return {"text": self.text, "blocks": list(self.blocks)}


type SdkText = PlainTextObject | MarkdownTextObject

_CONVERSATION_TYPES = {
    ConversationType.WORKSPACE_PUBLIC: "public",
    ConversationType.WORKSPACE_PRIVATE: "private",
    ConversationType.DIRECT: "im",
    ConversationType.GROUP_DIRECT: "mpim",
}


def _text(value: scene.SlackText) -> SdkText:
    """Draw a resolved Slack text object in its declared dialect."""
    if value.kind is scene.SlackTextKind.PLAIN:
        return _plain(value)
    return MarkdownTextObject(text=value.content, verbatim=value.verbatim)


def _plain(value: scene.SlackText) -> PlainTextObject:
    """Draw text for a Slack field restricted to ``plain_text``."""
    return PlainTextObject(text=value.content, emoji=value.emoji)


_RICH_TEXT_SHAPES = {
    scene.SlackRichTextShape.SECTION: RichTextSectionElement,
    scene.SlackRichTextShape.QUOTE: RichTextQuoteElement,
    scene.SlackRichTextShape.PREFORMATTED: RichTextPreformattedElement,
}


def _span(value: scene.SlackSpan) -> RichTextElement:
    flags = {
        "bold": value.bold,
        "italic": value.italic,
        "underline": value.underline,
        "strike": value.strike,
        "code": value.code,
    }
    style = {name: True for name, chosen in flags.items() if chosen} or None
    if value.date is not None:
        return RichTextElementParts.Date(
            timestamp=value.date.timestamp, format=value.date.format, fallback=value.content, style=style
        )
    if value.url is not None:
        return RichTextElementParts.Link(url=value.url, text=value.content, style=style)
    return RichTextElementParts.Text(text=value.content, style=style)


class _Drawer[BodyT: scene.SlackBody]:
    """Mechanically translate one validated Slack scene into SDK objects."""

    def __init__(
        self,
        document: scene.Scene[BodyT],
        plan: PlanResult[BodyT] | None,
        asset_resolver: AssetResolver | None,
    ) -> None:
        self.assets = scene.Asset.index_by_key(document.assets)
        self.asset_url_limit = min(document.body.asset_url_limit, SLACK_COMPONENT_LIMITS.url)
        self._downloads: dict[str, tuple[str, str]] = {}
        self.plan = plan
        self.asset_resolver = asset_resolver

    def blocks(self, values: Sequence[scene.SlackBlock]) -> tuple[Block, ...]:
        """Draw a sequence of scene blocks in order."""
        return tuple(self.block(value) for value in values)

    def block(self, value: scene.SlackBlock) -> Block:
        """Draw one closed-union Slack block."""
        match value:
            case scene.SlackSection():
                return self._section(value)
            case scene.SlackRichText(spans=spans, shape=shape):
                return RichTextBlock(elements=[_RICH_TEXT_SHAPES[shape](elements=[_span(span) for span in spans])])
            case scene.SlackHeader(text=text):
                return HeaderBlock(text=_plain(text))
            case scene.SlackContext(elements=elements):
                return ContextBlock(elements=[_text(element) for element in elements])
            case scene.SlackDivider():
                return DividerBlock()
            case scene.SlackImage():
                return self._image(value)
            case scene.SlackActions(elements=elements, block_id=block_id):
                return ActionsBlock(
                    elements=[self.element(element, index) for index, element in enumerate(elements)],
                    block_id=block_id,
                )
            case scene.SlackInput():
                return self._input(value)
            case scene.SlackTable(rows=rows):
                return TableBlock(rows=[[RawTextObject(text=cell.content).to_dict() for cell in row] for row in rows])
            case scene.SlackCard():
                return self.card(value)
            case scene.SlackCarousel(cards=cards):
                return CarouselBlock(elements=[self.card(card) for card in cards])
            case scene.SlackAlert():
                return AlertBlock(text=_text(value.message), level=value.style.value)

    def _section(self, value: scene.SlackSection) -> Block:
        return SectionBlock(
            text=None if value.text is None else _text(value.text),
            fields=[_text(field) for field in value.fields] or None,
            accessory=None if value.accessory is None else self.element(value.accessory),
        )

    def _image(self, value: scene.SlackImage) -> Block:
        return ImageBlock(
            image_url=value.image_url,
            alt_text=value.alt_text,
            title=None if value.title is None else _plain(value.title),
        )

    def _input(self, value: scene.SlackInput) -> Block:
        return InputBlock(
            block_id=value.block_id,
            label=_plain(value.label),
            element=self.input_element(value.element),
            optional=value.optional,
            hint=None if value.hint is None else _plain(value.hint),
        )

    def card(self, value: scene.SlackCard) -> CardBlock:
        """Draw a card shared by standalone and carousel positions."""
        return CardBlock(
            hero_image=(
                ImageElement(image_url=value.image_url, alt_text=value.title.content if value.title else "Card image")
                if value.image_url is not None
                else None
            ),
            title=None if value.title is None else _text(value.title),
            body=None if value.description is None else _text(value.description),
            actions=[self.button(button, index) for index, button in enumerate(value.actions)] or None,
        )

    def element(self, value: scene.SlackElement, index: int = 0) -> ButtonElement | InputInteractiveElement:
        """Draw an action or a section accessory."""
        if isinstance(value, scene.SlackButton):
            return self.button(value, index)
        return self.input_element(value)

    def input_element(self, value: scene.SlackInputElement) -> InputInteractiveElement:
        """Draw an element legal in an input block."""
        match value:
            case scene.SlackSelect():
                return self.select(value)
            case scene.SlackTextInput():
                return self._text_input(value)
            case scene.SlackNumberInput():
                return self._number_input(value)
            case scene.SlackDatePicker():
                return self._date_picker(value)
            case scene.SlackTimePicker():
                return self._time_picker(value)
            case scene.SlackCheckboxes():
                return self._checkboxes(value)
            case scene.SlackRadioButtons():
                return self._radio_buttons(value)

    def _text_input(self, value: scene.SlackTextInput) -> InputInteractiveElement:
        return PlainTextInputElement(
            action_id=value.action_id,
            initial_value=value.initial_value,
            placeholder=None if value.placeholder is None else _plain(value.placeholder),
            multiline=value.multiline,
            min_length=value.minimum_length,
            max_length=value.maximum_length,
        )

    def _number_input(self, value: scene.SlackNumberInput) -> InputInteractiveElement:
        return NumberInputElement(
            action_id=value.action_id,
            initial_value=value.initial_value,
            is_decimal_allowed=value.decimal_allowed,
            placeholder=None if value.placeholder is None else _plain(value.placeholder),
            min_value=value.minimum,
            max_value=value.maximum,
        )

    def _date_picker(self, value: scene.SlackDatePicker) -> InputInteractiveElement:
        return DatePickerElement(
            action_id=value.action_id,
            initial_date=value.initial_date,
            placeholder=None if value.placeholder is None else _plain(value.placeholder),
        )

    def _time_picker(self, value: scene.SlackTimePicker) -> InputInteractiveElement:
        return TimePickerElement(
            action_id=value.action_id,
            initial_time=value.initial_time,
            placeholder=None if value.placeholder is None else _plain(value.placeholder),
        )

    def _checkboxes(self, value: scene.SlackCheckboxes) -> InputInteractiveElement:
        options = self.options(value.options)
        return CheckboxesElement(
            action_id=value.action_id,
            options=options,
            initial_options=self.initial_options(options, value.options, value.initial_values),
        )

    def _radio_buttons(self, value: scene.SlackRadioButtons) -> InputInteractiveElement:
        options = self.options(value.options)
        initial = self.initial_options(
            options,
            value.options,
            () if value.initial_value is None else (value.initial_value,),
        )
        return RadioButtonsElement(
            action_id=value.action_id,
            options=options,
            initial_option=None if not initial else initial[0],
        )

    def button(self, value: scene.SlackButton, index: int) -> ButtonElement:
        """Draw one button and resolve its external destination if present."""
        url = value.url if value.asset is None else self.resolve_asset(value.asset, value.label.content)
        style = None if value.style is scene.SlackButtonStyle.DEFAULT else value.style.value
        return ButtonElement(
            text=_plain(value.label),
            action_id=action_id(value, index),
            url=url,
            value=value.value,
            style=style,
        )

    def select(self, value: scene.SlackSelect) -> InputInteractiveElement:
        """Draw one static, user, or conversation selector."""
        identifier = action_id(value)
        placeholder = None if value.placeholder is None else _plain(value.placeholder)
        if value.kind is scene.SlackSelectKind.STATIC:
            return self._static_select(value, identifier, placeholder)
        if value.kind is scene.SlackSelectKind.USERS:
            return self._user_select(value, identifier, placeholder)
        return self._conversation_select(value, identifier, placeholder)

    def _static_select(
        self, value: scene.SlackSelect, action_id: str, placeholder: PlainTextObject | None
    ) -> InputInteractiveElement:
        options = self.options(value.options)
        initial = self.initial_options(options, value.options, value.initial_values)
        if value.maximum > 1:
            return StaticMultiSelectElement(
                action_id=action_id,
                placeholder=placeholder,
                options=options,
                initial_options=initial,
                max_selected_items=value.maximum,
            )
        return StaticSelectElement(
            action_id=action_id,
            placeholder=placeholder,
            options=options,
            initial_option=None if not initial else initial[0],
        )

    def _user_select(
        self, value: scene.SlackSelect, action_id: str, placeholder: PlainTextObject | None
    ) -> InputInteractiveElement:
        if value.maximum > 1:
            return UserMultiSelectElement(
                action_id=action_id,
                placeholder=placeholder,
                initial_users=list(value.initial_values),
                max_selected_items=value.maximum,
            )
        return UserSelectElement(
            action_id=action_id,
            placeholder=placeholder,
            initial_user=None if not value.initial_values else value.initial_values[0],
        )

    def _conversation_select(
        self, value: scene.SlackSelect, action_id: str, placeholder: PlainTextObject | None
    ) -> InputInteractiveElement:
        included: list[str] = []
        for conversation_type in value.conversation_types:
            translated = _CONVERSATION_TYPES.get(conversation_type)
            if translated is None:
                message = f"Slack SDK cannot filter conversation type {conversation_type.value!r}"
                raise DrawInvariantError(message)
            if translated not in included:
                included.append(translated)
        filter_value = None if not included else ConversationFilter(include=included)
        if value.maximum > 1:
            return ConversationMultiSelectElement(
                action_id=action_id,
                placeholder=placeholder,
                initial_conversations=list(value.initial_values),
                max_selected_items=value.maximum,
                filter=filter_value,
            )
        return ConversationSelectElement(
            action_id=action_id,
            placeholder=placeholder,
            initial_conversation=None if not value.initial_values else value.initial_values[0],
            filter=filter_value,
        )

    @staticmethod
    def options(values: Sequence[scene.SlackOption]) -> list[Option]:
        """Draw a scene option sequence for an SDK choice element."""
        return [
            Option(
                value=value.value,
                text=_plain(value.label),
                description=None if value.description is None else _plain(value.description),
            )
            for value in values
        ]

    @staticmethod
    def initial_options(
        sdk_options: Sequence[Option],
        scene_options: Sequence[scene.SlackOption],
        selected: Sequence[str],
    ) -> list[Option]:
        """Resolve selected values to their exact SDK option instances."""
        by_value = {source.value: target for source, target in zip(scene_options, sdk_options, strict=True)}
        return [by_value[value] for value in selected]

    def resolve_asset(self, reference: scene.Asset, caption: str) -> str:
        """Resolve matching scene asset metadata to an absolute HTTPS URL.

        Try the custom resolver first, then a StoredAsset in plan.resources.
        The host must make the asset publicly reachable.
        """
        metadata = self.assets.get(reference.key)
        if metadata is None or metadata != reference:
            message = f"Slack asset {reference.key!r} has no matching scene metadata"
            raise DrawInvariantError(message)
        if (cached := self._downloads.get(reference.key)) is not None:
            return cached[1]
        resolved = self.asset_resolver(metadata) if self.asset_resolver is not None else None
        if resolved is None and self.plan is not None:
            resource = self.plan.asset(reference.key)
            if resource is not None and isinstance(resource.source, StoredAsset):
                if (resource.name, resource.media_type) != (metadata.name, metadata.media_type):
                    message = f"Slack asset {reference.key!r} does not match the supplied plan"
                    raise DrawInvariantError(message)
                resolved = resource.source.reference
        if resolved is not None and len(resolved) > self.asset_url_limit:
            message = f"Slack asset {reference.key!r} URL exceeds {self.asset_url_limit} characters"
            raise DrawInvariantError(message)
        if resolved is None or http_url(resolved, https_only=True) is None:
            message = f"Slack asset {reference.key!r} requires a public HTTPS URL from StoredAsset or asset_resolver"
            raise DrawInvariantError(message)
        self._downloads[reference.key] = (caption, resolved)
        return resolved

    def fallback_text(self, text: str, limit: int) -> str:
        # The host can replace a stored URL during drawing. Append each final
        # destination once without truncating links or displacing planned text.
        remaining = limit - len(text)
        if not self._downloads or remaining <= 0:
            return text
        lines = [text] if text else []
        # Direct URL buttons already include the escaped URL on its own line.
        seen = set(text.splitlines())
        for caption, url in self._downloads.values():
            destination = escape(url, quote=False)
            available = remaining - bool(lines)
            if destination in seen or len(destination) > available:
                continue
            seen.add(destination)
            label = escape(caption, quote=False)
            labelled = f"{label} · {destination}"
            line = labelled if text != label and len(labelled) <= available else destination
            lines.append(line)
            remaining = available - len(line)
        return "\n".join(lines)


def _validate_scene[BodyT: scene.SlackBody](
    document: scene.Scene[BodyT],
    *,
    target: str,
    body_type: type[BodyT],
    capability: SlackAdapterCapability,
    profile: SlackSdkProfile,
) -> BodyT:
    """Validate scene/profile identity and return the narrowed body."""
    require_slack_sdk_capability(profile, capability, f"draw {target}")
    if document.protocol != scene.Codec.protocol:
        message = f"Slack renderer cannot draw scene protocol {document.protocol}"
        raise DrawInvariantError(message)
    if document.target != target:
        message = f"Slack renderer for {target!r} cannot draw target {document.target!r}"
        raise DrawInvariantError(message)
    if document.target_version != 1:
        message = f"Slack renderer cannot draw target version {document.target_version}"
        raise DrawInvariantError(message)
    if not isinstance(document.body, body_type):
        message = f"Slack renderer cannot draw a {type(document.body).__name__} body"
        raise DrawInvariantError(message)
    return document.body


def _validate_sdk(value: Block | View) -> None:
    """Ask the Slack SDK to validate one fully drawn object."""
    try:
        value.to_dict()
    except (SlackObjectFormationError, TypeError, ValueError) as error:
        message = f"Slack SDK rejected planned Block Kit: {error}"
        raise DrawInvariantError(message) from error


def _audit[BodyT: scene.SlackBody](surface: SlackSurface[BodyT], body: BodyT) -> None:
    """Refuse to draw a body that breaks Slack's hard limits for its surface."""
    if problems := surface.audit(body):
        raise DrawInvariantError(problems[0].message)


class _SlackRenderer[BodyT: scene.SlackBody, OutputT](Renderer[BodyT, OutputT]):
    """Resolve download destinations on any surface, preferring the injected resolver."""

    def __init__(
        self,
        *,
        adapter: SlackSdkProfile = SLACK_SDK_ADAPTER,
        asset_resolver: AssetResolver | None = None,
    ) -> None:
        self.adapter = adapter
        self.asset_resolver = asset_resolver


class MessageRenderer(_SlackRenderer[scene.SlackMessage, MessagePayload]):
    """Draw planned Slack messages into validated SDK blocks.

    asset_resolver takes precedence over StoredAsset references in the optional plan.
    The returned payload contains text and blocks; the host chooses where to send it.
    """

    @override
    def draw(
        self,
        document: scene.Scene[scene.SlackMessage],
        *,
        plan: PlanResult[scene.SlackMessage] | None = None,
    ) -> MessagePayload:
        """Draw one planned Slack message."""
        body = _validate_scene(
            document,
            target="slack.block-kit.message",
            body_type=scene.SlackMessage,
            capability=SlackAdapterCapability.RENDER_SLACK_MESSAGE,
            profile=self.adapter,
        )
        surface = MessageSurface()
        _audit(surface, body)
        drawer = _Drawer(document, plan, self.asset_resolver)
        blocks = drawer.blocks(body.blocks)
        for block in blocks:
            _validate_sdk(block)
        limit = min(surface.limits.fallback_text, body.fallback_text_limit)
        return MessagePayload(drawer.fallback_text(body.text, limit), blocks)


class ModalRenderer(_SlackRenderer[scene.SlackModalView, View]):
    """Draw planned Slack modal scenes into SDK views."""

    @override
    def draw(
        self,
        document: scene.Scene[scene.SlackModalView],
        *,
        plan: PlanResult[scene.SlackModalView] | None = None,
    ) -> View:
        """Draw one planned Slack modal view."""
        body = _validate_scene(
            document,
            target="slack.block-kit.modal",
            body_type=scene.SlackModalView,
            capability=SlackAdapterCapability.RENDER_SLACK_MODAL,
            profile=self.adapter,
        )
        _audit(ModalSurface(), body)
        drawer = _Drawer(document, plan, self.asset_resolver)
        result = View(
            type="modal",
            callback_id=body.callback_id,
            title=_plain(body.title),
            submit=_plain(body.submit),
            close=_plain(body.close),
            blocks=drawer.blocks(body.blocks),
            private_metadata=body.private_metadata,
        )
        _validate_sdk(result)
        return result


class HomeRenderer(_SlackRenderer[scene.SlackHomeView, View]):
    """Draw planned Slack App Home scenes into SDK views."""

    @override
    def draw(
        self,
        document: scene.Scene[scene.SlackHomeView],
        *,
        plan: PlanResult[scene.SlackHomeView] | None = None,
    ) -> View:
        """Draw one planned Slack App Home view."""
        body = _validate_scene(
            document,
            target="slack.block-kit.home",
            body_type=scene.SlackHomeView,
            capability=SlackAdapterCapability.RENDER_SLACK_HOME,
            profile=self.adapter,
        )
        _audit(HomeSurface(), body)
        drawer = _Drawer(document, plan, self.asset_resolver)
        result = View(
            type="home",
            callback_id=body.callback_id,
            blocks=drawer.blocks(body.blocks),
            private_metadata=body.private_metadata,
        )
        _validate_sdk(result)
        return result


__all__ = [
    "AssetResolver",
    "HomeRenderer",
    "MessagePayload",
    "MessagePayloadKwargs",
    "MessageRenderer",
    "ModalRenderer",
]
