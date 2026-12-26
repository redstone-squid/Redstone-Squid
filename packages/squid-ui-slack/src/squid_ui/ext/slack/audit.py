"""Check Slack scene blocks against Block Kit limits.

One audit serves planning and drawing. Composition attributes each problem to the
offer whose blocks caused it, validation rejects a built body that has any, and the
renderers refuse to draw one. The audit reports problems and repairs nothing.
"""

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal, InvalidOperation

from squid_ui.content.assets import http_url
from squid_ui.ext.slack import scene
from squid_ui.ext.slack.limits import SlackLimits

INPUT_TEXT_LIMIT = 2000
"""Block Kit's cap on an input block's label and hint."""


@dataclass(frozen=True, slots=True)
class LimitExceeded:
    """A value longer or more numerous than its Block Kit limit allows."""

    name: str
    """Dotted field name, such as ``button.label``."""
    used: int
    capacity: int

    @property
    def message(self) -> str:
        return f"Slack {self.name.replace('.', ' ')} uses {self.used}; limit is {self.capacity}"


@dataclass(frozen=True, slots=True)
class InvalidShape:
    """A structural rule a block breaks regardless of size."""

    message: str


type Problem = LimitExceeded | InvalidShape


def action_id(value: scene.SlackElement, index: int = 0) -> str:
    """Resolve the identifier Slack receives, including buttons without a callback."""
    if isinstance(value, scene.SlackButton | scene.SlackSelect):
        if value.action is not None:
            return value.action.action
        if value.route is not None:
            return value.route.route_id
    if isinstance(value, scene.SlackButton):
        if value.url is not None:
            prefix, destination = "url", value.url
        else:
            assert value.asset is not None
            prefix, destination = "asset", value.asset.key
        # Packing and audit need an ID even for a malformed URL. Let the URL check report it.
        digest = hashlib.blake2s(destination.encode(errors="surrogatepass"), digest_size=12).hexdigest()
        return f"squid:{prefix}:{digest}:{index}"
    assert value.action_id is not None
    return value.action_id


class BlockAudit:
    """Collect every problem in a sequence of blocks for one surface's limits."""

    def __init__(self, limits: SlackLimits) -> None:
        self.limits = limits
        self.problems: list[Problem] = []

    def blocks(self, blocks: Iterable[scene.SlackBlock]) -> list[Problem]:
        for block in blocks:
            self.block(block)
        return self.problems

    def length(self, name: str, value: str, capacity: int, *, required: bool = False) -> None:
        if len(value) > capacity:
            self.problems.append(LimitExceeded(name, len(value), capacity))
        elif required and not value:
            self.problems.append(InvalidShape(f"Slack {name.replace('.', ' ')} cannot be empty"))

    def plain(self, name: str, value: scene.SlackText | None, capacity: int) -> None:
        if value is None:
            return
        self.length(name, value.content, capacity, required=True)
        if value.kind is not scene.SlackTextKind.PLAIN:
            self.shape(f"Slack {name.replace('.', ' ')} requires plain text")

    def count(self, name: str, used: int, capacity: int) -> None:
        if used > capacity:
            self.problems.append(LimitExceeded(name, used, capacity))

    def shape(self, message: str) -> None:
        self.problems.append(InvalidShape(message))

    def choices(self, options: tuple[scene.SlackOption, ...], selected: tuple[str, ...]) -> None:
        available = {option.value for option in options}
        if len(available) != len(options):
            self.shape("Slack option values must be unique")
        if any(item not in available for item in selected):
            self.shape("Slack initial value is not in its option set")
        for option in options:
            self.option(option)

    def option(self, value: scene.SlackOption) -> None:
        components = self.limits.components
        self.plain("option.label", value.label, components.option_label)
        self.length("option.value", value.value, components.option_value, required=True)
        self.plain("option.description", value.description, components.option_description)

    def actions(self, elements: Iterable[scene.SlackElement]) -> None:
        identifiers: set[str] = set()
        for index, value in enumerate(elements):
            identifier = self.element(value, index)
            if identifier in identifiers:
                self.shape(f"Slack action ID {identifier!r} occurs twice in one block")
            identifiers.add(identifier)

    def element(self, value: scene.SlackElement, index: int = 0) -> str:
        components = self.limits.components
        if isinstance(value, scene.SlackSelect | scene.SlackCheckboxes):
            if not all(value.initial_values):
                self.shape("Slack initial values cannot be empty strings")
            if len(set(value.initial_values)) != len(value.initial_values):
                self.shape("Slack initial values must be unique")
        match value:
            case scene.SlackButton():
                self.plain("button.label", value.label, components.button_label)
                if value.value is not None:
                    self.length("button.value", value.value, components.button_value, required=True)
                if value.url is not None:
                    self.length("button.url", value.url, components.url)
                    if http_url(value.url) is None:
                        self.shape("Slack URL buttons require an absolute HTTP or HTTPS URL")
            case scene.SlackSelect():
                self.plain("select.placeholder", value.placeholder, components.placeholder)
                if value.minimum < 0 or value.maximum < max(1, value.minimum):
                    self.shape("Slack selector minimum and maximum are inconsistent")
                if value.kind == scene.SlackSelectKind.STATIC and value.maximum > len(value.options):
                    self.shape("Slack selector maximum exceeds its options")
                if len(value.initial_values) > value.maximum:
                    self.shape("Slack selector has more initial values than its maximum")
                self.count("select.values", value.maximum, components.select_options)
                self.count("select.options", len(value.options), components.select_options)
                if value.kind is scene.SlackSelectKind.STATIC:
                    self.choices(value.options, value.initial_values)
            case scene.SlackTextInput() | scene.SlackNumberInput() | scene.SlackDatePicker() | scene.SlackTimePicker():
                self.plain("input.placeholder", value.placeholder, components.placeholder)
                self.input_value(value)
            case scene.SlackCheckboxes() | scene.SlackRadioButtons():
                if not value.options:
                    self.shape("Slack checkbox and radio groups need an option")
                self.count("choice.options", len(value.options), components.choice_options)
                selected = (
                    value.initial_values
                    if isinstance(value, scene.SlackCheckboxes)
                    else (() if value.initial_value is None else (value.initial_value,))
                )
                self.choices(value.options, selected)
        identifier = action_id(value, index)
        self.length("action.id", identifier, components.action_id, required=True)
        return identifier

    def input_value(
        self, value: scene.SlackTextInput | scene.SlackNumberInput | scene.SlackDatePicker | scene.SlackTimePicker
    ) -> None:
        match value:
            case scene.SlackTextInput():
                limit = self.limits.components.text_input_length
                if value.initial_value is not None:
                    self.length("input.initial_value", value.initial_value, limit)
                minimum = 0 if value.minimum_length is None else value.minimum_length
                maximum = limit if value.maximum_length is None else value.maximum_length
                if minimum < 0 or maximum < max(1, minimum):
                    self.shape("Slack text input length bounds are inconsistent")
                self.count("input.min_length", minimum, limit)
                self.count("input.max_length", maximum, limit)
            case scene.SlackNumberInput():
                if not value.valid_initial_value:
                    self.shape("Slack number input has an invalid initial value")
                try:
                    lower = None if value.minimum is None else Decimal(value.minimum)
                    upper = None if value.maximum is None else Decimal(value.maximum)
                except InvalidOperation:
                    self.shape("Slack number input bounds must be numbers")
                    return
                if any(bound is not None and not bound.is_finite() for bound in (lower, upper)):
                    self.shape("Slack number input bounds must be finite")
                elif lower is not None and upper is not None and lower > upper:
                    self.shape("Slack number input minimum exceeds maximum")
            case scene.SlackDatePicker(initial_date=day) if day is not None:
                try:
                    valid = date.fromisoformat(day).isoformat() == day
                except ValueError:
                    valid = False
                if not valid:
                    self.shape("Slack date picker needs an initial date in YYYY-MM-DD format")
            case scene.SlackTimePicker(initial_time=clock) if clock is not None:
                try:
                    valid = time.fromisoformat(clock).strftime("%H:%M") == clock
                except ValueError:
                    valid = False
                if not valid:
                    self.shape("Slack time picker needs an initial time in HH:MM format")

    def block(self, value: scene.SlackBlock) -> None:
        components = self.limits.components
        match value:
            case scene.SlackSection(text=text, fields=fields, accessory=accessory):
                if text is None and not fields:
                    self.shape("Slack sections need text or fields")
                if text is not None:
                    self.length("section.text", text.content, components.section_text, required=True)
                self.count("section.fields", len(fields), components.section_fields)
                for field in fields:
                    self.length("section.field", field.content, components.section_field_text, required=True)
                if accessory is not None:
                    self.element(accessory)
            case scene.SlackRichText(spans=spans):
                # Slack documents no limit for rich text, so hold it to a section's.
                self.count("rich_text.text", sum(len(span.content) for span in spans), components.section_text)
                if not spans or not all(span.content for span in spans):
                    self.shape("Slack rich text cannot be empty")
                for span in spans:
                    if span.url is not None:
                        self.length("rich_text.url", span.url, components.url)
                        if http_url(span.url) is None:
                            self.shape("Slack links require an absolute HTTP or HTTPS URL")
            case scene.SlackHeader(text=text):
                self.plain("header.text", text, components.header_text)
            case scene.SlackContext(elements=elements):
                if not elements:
                    self.shape("Slack context needs an element")
                self.count("context.elements", len(elements), components.context_elements)
                for element in elements:
                    self.length("context.text", element.content, components.section_text, required=True)
            case scene.SlackActions(elements=elements, block_id=block_id):
                if not elements:
                    self.shape("Slack actions need an element")
                self.count("actions.elements", len(elements), components.actions_elements)
                if block_id is not None:
                    self.length("block.id", block_id, components.block_id, required=True)
                self.actions(elements)
            case scene.SlackInput(block_id=block_id, label=label, element=element, hint=hint):
                self.length("block.id", block_id, components.block_id, required=True)
                self.plain("input.label", label, INPUT_TEXT_LIMIT)
                self.plain("input.hint", hint, INPUT_TEXT_LIMIT)
                self.element(element)
            case scene.SlackImage(image_url=url, alt_text=alt, title=title):
                self.length("image.url", url, components.url)
                if http_url(url, https_only=True) is None:
                    self.shape("Slack images require an absolute HTTPS URL")
                self.length("image.alt_text", alt, components.image_text, required=True)
                self.plain("image.title", title, components.image_text)
            case scene.SlackTable(rows=rows):
                if not rows or any(not row for row in rows):
                    self.shape("Slack table rows need a cell")
                if any(cell.kind is not scene.SlackTextKind.PLAIN for row in rows for cell in row):
                    self.shape("Slack table cells require plain text")
                if any(not cell.content for row in rows for cell in row):
                    self.shape("Slack table cells cannot be empty")
                self.count("table.rows", len(rows), components.table_rows)
                self.count("table.columns", max((len(row) for row in rows), default=0), components.table_columns)
                self.count("table.text", value.text_length, components.table_text)
            case scene.SlackCard(title=title, description=description, actions=actions, image_url=url):
                if url is not None:
                    self.length("card.image.url", url, components.url)
                    if http_url(url, https_only=True) is None:
                        self.shape("Slack card images require an absolute HTTPS URL")
                if title is not None:
                    self.length("card.title", title.content, components.card_title)
                if description is not None:
                    self.length("card.body", description.content, components.card_body)
                self.actions(actions)
            case scene.SlackCarousel(cards=cards):
                if not cards:
                    self.shape("Slack carousel needs a card")
                self.count("carousel.cards", len(cards), components.carousel_cards)
                for card in cards:
                    self.block(card)
            case scene.SlackAlert(title=title, text=text):
                if text is not None and (
                    title.kind is not text.kind
                    or (
                        title.emoji != text.emoji
                        if title.kind is scene.SlackTextKind.PLAIN
                        else title.verbatim != text.verbatim
                    )
                ):
                    self.shape("Slack alert title and text must use the same formatting")
                self.length("alert.text", value.message.content, components.alert_text, required=True)
            case scene.SlackDivider():
                pass
