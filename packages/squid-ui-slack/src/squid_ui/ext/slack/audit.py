"""Check Slack scene blocks against Block Kit limits.

One audit serves planning and drawing. Composition attributes each problem to the
offer whose blocks caused it, validation rejects a built body that has any, and the
renderers refuse to draw one. The audit reports problems and repairs nothing.
"""

from collections.abc import Iterable
from dataclasses import dataclass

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

    def count(self, name: str, used: int, capacity: int) -> None:
        if used > capacity:
            self.problems.append(LimitExceeded(name, used, capacity))

    def shape(self, message: str) -> None:
        self.problems.append(InvalidShape(message))

    def option(self, value: scene.SlackOption) -> None:
        components = self.limits.components
        self.length("option.label", value.label.content, components.option_label, required=True)
        self.length("option.value", value.value, components.option_value, required=True)
        if value.description is not None:
            self.length("option.description", value.description.content, components.option_description)

    def element(self, value: scene.SlackElement) -> None:
        components = self.limits.components
        match value:
            case scene.SlackButton():
                self.length("button.label", value.label.content, components.button_label, required=True)
                if value.value is not None:
                    self.length("button.value", value.value, components.button_value)
                if value.url is not None:
                    self.length("button.url", value.url, components.url)
                identifier = (
                    value.action.action
                    if value.action is not None
                    else value.route.route_id
                    if value.route is not None
                    else None
                )
            case scene.SlackSelect():
                if value.placeholder is not None:
                    self.length("select.placeholder", value.placeholder.content, components.placeholder)
                if value.minimum < 0 or value.maximum < max(1, value.minimum):
                    self.shape("Slack selector minimum and maximum are inconsistent")
                if value.kind == scene.SlackSelectKind.STATIC and value.maximum > len(value.options):
                    self.shape("Slack selector maximum exceeds its options")
                if len(value.initial_values) > value.maximum:
                    self.shape("Slack selector has more initial values than its maximum")
                self.count("select.values", value.maximum, components.select_options)
                self.count("select.options", len(value.options), components.select_options)
                for option in value.options:
                    self.option(option)
                identifier = (
                    value.action.action
                    if value.action is not None
                    else value.route.route_id
                    if value.route is not None
                    else value.action_id
                )
            case scene.SlackTextInput() | scene.SlackDatePicker() | scene.SlackTimePicker():
                if value.placeholder is not None:
                    self.length("input.placeholder", value.placeholder.content, components.placeholder)
                identifier = value.action_id
            case scene.SlackCheckboxes() | scene.SlackRadioButtons():
                if not value.options:
                    self.shape("Slack checkbox and radio groups need an option")
                self.count("choice.options", len(value.options), components.choice_options)
                for option in value.options:
                    self.option(option)
                selected = (
                    value.initial_values
                    if isinstance(value, scene.SlackCheckboxes)
                    else (() if value.initial_value is None else (value.initial_value,))
                )
                available = {option.value for option in value.options}
                if any(item not in available for item in selected):
                    self.shape("Slack checkbox or radio initial value is not in its option set")
                identifier = value.action_id
            case scene.SlackNumberInput():
                identifier = value.action_id
        if identifier is not None:
            self.length("action.id", identifier, components.action_id, required=True)

    def block(self, value: scene.SlackBlock) -> None:
        components = self.limits.components
        match value:
            case scene.SlackSection(text=text, fields=fields, accessory=accessory):
                if text is not None:
                    self.length("section.text", text.content, components.section_text)
                self.count("section.fields", len(fields), components.section_fields)
                for field in fields:
                    self.length("section.field", field.content, components.section_field_text)
                if accessory is not None:
                    self.element(accessory)
            case scene.SlackHeader(text=text):
                if text.kind != scene.SlackTextKind.PLAIN:
                    self.shape("Slack headers require plain text")
                self.length("header.text", text.content, components.header_text, required=True)
            case scene.SlackContext(elements=elements):
                if not elements:
                    self.shape("Slack context needs an element")
                self.count("context.elements", len(elements), components.context_elements)
                for element in elements:
                    self.length("context.text", element.content, components.section_text)
            case scene.SlackActions(elements=elements, block_id=block_id):
                if not elements:
                    self.shape("Slack actions need an element")
                self.count("actions.elements", len(elements), components.actions_elements)
                if block_id is not None:
                    self.length("block.id", block_id, components.block_id, required=True)
                for element in elements:
                    self.element(element)
            case scene.SlackInput(block_id=block_id, label=label, element=element, hint=hint):
                self.length("block.id", block_id, components.block_id, required=True)
                self.length("input.label", label.content, INPUT_TEXT_LIMIT)
                if hint is not None:
                    self.length("input.hint", hint.content, INPUT_TEXT_LIMIT)
                self.element(element)
            case scene.SlackImage(image_url=url):
                self.length("image.url", url, components.url)
            case scene.SlackTable(rows=rows):
                if not rows or any(not row for row in rows):
                    self.shape("Slack table rows need a cell")
                self.count("table.rows", len(rows), components.table_rows)
                self.count("table.columns", max((len(row) for row in rows), default=0), components.table_columns)
                self.count("table.text", sum(len(cell.content) for row in rows for cell in row), components.table_text)
            case scene.SlackCard(title=title, description=description, actions=actions):
                if title is not None:
                    self.length("card.title", title.content, components.card_title)
                if description is not None:
                    self.length("card.body", description.content, components.card_body)
                for action in actions:
                    self.element(action)
            case scene.SlackCarousel(cards=cards):
                if not cards:
                    self.shape("Slack carousel needs a card")
                self.count("carousel.cards", len(cards), components.carousel_cards)
                for card in cards:
                    self.block(card)
            case scene.SlackAlert(title=title, text=text):
                content = title.content if text is None else f"{title.content}\n{text.content}"
                self.length("alert.text", content, components.alert_text, required=True)
            case scene.SlackDivider():
                pass


def block_texts(blocks: Iterable[scene.SlackBlock]) -> tuple[str, ...]:
    """Text a screen reader gets from these blocks, in the order a message's fallback joins it."""
    texts: list[str] = []
    for block in blocks:
        match block:
            case scene.SlackInput():
                texts.extend(text.content for text in input_texts(block))
            case scene.SlackActions(elements=elements):
                for element in elements:
                    if isinstance(element, scene.SlackSelect):
                        texts.extend(option.label.content for option in element.options)
                    else:
                        texts.append(element.label.content)
            case scene.SlackSection(text=value) if value is not None:
                texts.append(value.content)
            case scene.SlackHeader(text=value):
                texts.append(value.content)
            case scene.SlackContext(elements=elements):
                texts.extend(value.content for value in elements)
            case scene.SlackImage(alt_text=description):
                texts.append(description)
            case scene.SlackTable(rows=rows):
                texts.extend(cell.content for row in rows for cell in row)
            case _:
                pass
    return tuple(texts)


def input_texts(block: scene.SlackInput) -> tuple[scene.SlackText, ...]:
    """The label, hint, placeholder, and option texts of one form input."""
    element = block.element
    placeholder = (
        (element.placeholder,)
        if isinstance(element, scene.SlackTextInput | scene.SlackDatePicker | scene.SlackTimePicker | scene.SlackSelect)
        and element.placeholder is not None
        else ()
    )
    options = (
        element.options
        if isinstance(element, scene.SlackSelect | scene.SlackCheckboxes | scene.SlackRadioButtons)
        else ()
    )
    return (
        block.label,
        *placeholder,
        *(
            text
            for option in options
            for text in (option.label, *((option.description,) if option.description is not None else ()))
        ),
        *((block.hint,) if block.hint is not None else ()),
    )
