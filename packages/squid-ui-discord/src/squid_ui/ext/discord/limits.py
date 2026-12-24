"""Discord component, embed, and message limits used by planning.

ComponentLimits describes individual controls and modals. EmbedLimits describes one
embed, while MessageLimits subclasses declare the independent message-wide budgets.
Custom limit instances can reduce these defaults for tests or reserved capacity.

API references for checking the defaults:

- https://docs.discord.com/developers/resources/message
- https://docs.discord.com/developers/components/reference
- https://docs.discord.com/developers/components/overview
"""

from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass, replace
from typing import Literal, Self, override

from squid_ui.content.assets import http_url
from squid_ui.target_types import Axis as Axis


class DiscordAxis:
    """Native message content and embed resources."""

    CONTENT_TEXT = Axis("content_text")
    EMBED_TEXT = Axis("embed_text")
    EMBEDS = Axis("embeds")


TEXT_AXES = frozenset({Axis.DISPLAY_TEXT, DiscordAxis.CONTENT_TEXT, DiscordAxis.EMBED_TEXT})

ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"


@dataclass(frozen=True, slots=True)
class ComponentLimits:
    """Limits for individual Discord controls and modals, shared by both message modes."""

    # ActionRow.
    row_buttons: int = 5
    """Buttons per action row; a select occupies the entire row."""
    button_label: int = 80
    link_url: int = 512

    # Select menus.
    select_options: int = 25
    select_placeholder: int = 150
    option_label: int = 100
    option_value: int = 100
    option_description: int = 100

    # Modals.
    modal_title: int = 45
    modal_components: int = 5
    modal_group_options: int = 10
    modal_files: int = 10
    modal_text: int = 4000
    label_text: int = 45
    label_description: int = 100
    text_input_placeholder: int = 100
    text_input_value: int = 4000
    """Cap on a TextInput's value, default, and max_length."""

    custom_id: int = 100

    def custom_id_problems(self, ids: Iterable[object]) -> Iterator[str]:
        """Check identifiers within a single message or a single modal's inputs."""
        seen: set[str] = set()
        for value in ids:
            if not isinstance(value, str):
                continue
            if not 1 <= len(value) <= self.custom_id:
                yield f"custom id is {len(value)} chars (expected 1-{self.custom_id})"
            if value in seen:
                yield f"custom id {value!r} appears twice"
            seen.add(value)

    @staticmethod
    def link_problem(url: object) -> str | None:
        """Check web and Discord deep links on native buttons."""
        if isinstance(url, str):
            # Deep links use the same authority and path syntax as web links.
            scheme, _, rest = url.partition(":")
            if http_url(f"https:{rest}" if scheme.lower() == "discord" else url) is not None:
                return None
        return "link buttons require an absolute HTTP, HTTPS or Discord URL"

    def button_overflows(self, label: str | None, url: str | None) -> Iterator[tuple[str, int, int]]:
        if label and len(label) > self.button_label:
            yield "button.label", len(label), self.button_label
        if url and len(url) > self.link_url:
            yield "button.url", len(url), self.link_url

    def select_overflows(self, placeholder: str | None, count: int) -> Iterator[tuple[str, int, int]]:
        if placeholder and len(placeholder) > self.select_placeholder:
            yield "select.placeholder", len(placeholder), self.select_placeholder
        if count > self.select_options:
            yield "select.options", count, self.select_options

    def text_input_problem(self, minimum: int | None, maximum: int | None) -> str | None:
        minimum = 0 if minimum is None else minimum
        maximum = self.text_input_value if maximum is None else maximum
        if not 0 <= minimum <= maximum <= self.text_input_value or maximum < 1:
            return f"incompatible text length bounds {minimum}-{maximum} for capacity {self.text_input_value}"
        return None

    def file_upload_problem(self, minimum: int | None, maximum: int | None) -> str | None:
        minimum = 0 if minimum is None else minimum
        maximum = 1 if maximum is None else maximum
        if not 0 <= minimum <= maximum <= self.modal_files or maximum < 1:
            return f"incompatible upload bounds {minimum}-{maximum} for capacity {self.modal_files}"
        return None

    def selection_problem(
        self,
        minimum: int | None,
        maximum: int | None,
        defaults: int,
        options: int | None = None,
        *,
        kind: Literal["select", "radio", "checkboxes"] = "select",
    ) -> str | None:
        """Check static and entity selects, radio groups and checkbox groups.

        Omit the option count for entity selects populated by Discord.
        """
        minimum = 0 if minimum is None else minimum
        maximum = 1 if maximum is None else maximum
        capacity = self.select_options if kind == "select" else self.modal_group_options
        if options is not None:
            if kind == "radio" and options < 2:
                return "radio groups need at least two options"
            capacity = min(capacity, options)
        if not 0 <= minimum <= maximum <= capacity or maximum < 1:
            return f"incompatible selection bounds {minimum}-{maximum} for capacity {capacity}"
        if defaults > maximum:
            return f"{defaults} defaults exceed max_values {maximum}"
        return None

    def option_overflows(self, label: str, value: str, description: str | None) -> Iterator[tuple[str, int, int]]:
        if len(label) > self.option_label:
            yield "select.option.label", len(label), self.option_label
        if len(value) > self.option_value:
            yield "select.option.value", len(value), self.option_value
        if description and len(description) > self.option_description:
            yield "select.option.description", len(description), self.option_description


COMPONENT_LIMITS = ComponentLimits()
"""The component caps currently enforced by Discord, in either message mode."""


@dataclass(frozen=True, slots=True)
class EmbedLimits:
    """Limits for one embed's fields; the shared aggregate text budget lives on ClassicLimits."""

    title: int = 256
    description: int = 4096
    fields: int = 25
    field_name: int = 256
    field_value: int = 1024
    footer: int = 2048
    author: int = 256


EMBED_LIMITS = EmbedLimits()
"""The per-embed caps currently enforced by Discord."""


def _cap_values(value: object, prefix: str = "") -> Iterator[tuple[str, object]]:
    """Every leaf cap under `value`, by dotted name."""
    if not is_dataclass(value) or isinstance(value, type):
        return
    for cap in fields(value):
        held = getattr(value, cap.name)
        name = f"{prefix}{cap.name}"
        if is_dataclass(held) and not isinstance(held, type):
            yield from _cap_values(held, f"{name}.")
        else:
            yield name, held


@dataclass(frozen=True, slots=True)
class MessageLimits(ABC):
    """Shared Discord limits and the interface for mode-specific resource budgets.

    Subclasses declare their own axes so separate text pools and component
    counting rules remain independent.
    """

    components: ComponentLimits = COMPONENT_LIMITS
    attachments: int = 10
    """Files per message. Discord's own cap, not discord.py's; the message docs omit it."""
    embeds: EmbedLimits | None = None
    """Per-embed limits, or None when this message mode cannot contain embeds."""

    @property
    @abstractmethod
    def capacities(self) -> Mapping[Axis, int]:
        """Available capacity by resource axis for this message mode."""

    @abstractmethod
    def with_capacities(self, reductions: Mapping[Axis, int]) -> Self:
        """These limits with each named amount withheld from that axis, clamped at zero.

        Axes this mode does not budget are ignored; `Target.reserve` rejects those by name
        before it gets here, so reaching this method with one is already a caller's bug.
        """

    @property
    @abstractmethod
    def text_axes(self) -> Mapping[Axis, int]:
        """Independent text capacities; allocation runs separately for each pool."""

    @abstractmethod
    def fits_controls(self, controls: int, rows: int) -> bool:
        """Whether a message of this mode could hold that many controls in that many rows.

        The semantic adapters ask this to decide whether laying actions out individually is
        even offerable. They must not ask it in one mode's units: a V2 message spends its
        component budget on rows and buttons alike, while a classic message counts view
        children and action rows against separate caps.
        """

    @property
    @abstractmethod
    def component_budget(self) -> int:
        """The most components one page of this mode may spend."""

    def digest(self) -> tuple[tuple[str, object], ...]:
        """Every cap these limits hold, by dotted name in name order, for a stable digest.

        A target's fingerprint covers this, so two targets sharing an id but differing in
        any cap are told apart rather than silently interchanged.
        """
        return tuple(sorted(_cap_values(self)))


@dataclass(frozen=True, slots=True)
class V2Limits(MessageLimits):
    """Hard limits for a Components V2 message and its children."""

    # Message-wide budgets.
    total_text: int = 4000
    """Combined length of all TextDisplay content in one message."""
    total_components: int = 40
    """Components per message, counting nested children."""

    # Section and media.
    section_texts: int = 3
    """TextDisplay children per Section, excluding the accessory."""
    gallery_items: int = 10
    gallery_item_description: int = 1024

    # Collapsible.
    collapsible_items: int = 10
    collapsible_label: int = 100
    collapsible_description: int = 100

    def collapsible_overflows(self, label: str, description: str | None) -> Iterator[tuple[str, int, int]]:
        if len(label) > self.collapsible_label:
            yield "collapsible.label", len(label), self.collapsible_label
        if description and len(description) > self.collapsible_description:
            yield "collapsible.description", len(description), self.collapsible_description

    # Overflow menu.
    overflow_groups: int = 8
    overflow_items: int = 8
    """Items across every group of one menu."""
    overflow_group_label: int = 80
    overflow_description: int = 100

    def overflow_problems(
        self, groups: Sequence[tuple[str | None, Sequence[tuple[str | None, str | None]]]]
    ) -> Iterator[str]:
        """Check a menu given each group's label and its items' labels and descriptions."""
        if not 1 <= len(groups) <= self.overflow_groups:
            yield f"overflow menu has {len(groups)} groups (expected 1-{self.overflow_groups})"
        if (count := sum(len(items) for _, items in groups)) > self.overflow_items:
            yield f"overflow menu has {count} items (limit {self.overflow_items})"
        for group_label, items in groups:
            if not items:
                yield "overflow menu group needs an item"
            if group_label is not None and not 1 <= len(group_label) <= self.overflow_group_label:
                yield f"overflow menu group label is {len(group_label)} chars (expected 1-{self.overflow_group_label})"
            for label, description in items:
                if not label:
                    yield "overflow menu item needs a label"
                if description is not None and not 1 <= len(description) <= self.overflow_description:
                    yield (
                        f"overflow menu item description is {len(description)} chars "
                        f"(expected 1-{self.overflow_description})"
                    )

    @property
    @override
    def capacities(self) -> Mapping[Axis, int]:
        return {
            Axis.DISPLAY_TEXT: self.total_text,
            Axis.COMPONENTS: self.total_components,
            Axis.ATTACHMENTS: self.attachments,
        }

    @override
    def with_capacities(self, reductions: Mapping[Axis, int]) -> Self:
        return replace(
            self,
            total_text=max(0, self.total_text - reductions.get(Axis.DISPLAY_TEXT, 0)),
            total_components=max(0, self.total_components - reductions.get(Axis.COMPONENTS, 0)),
            attachments=max(0, self.attachments - reductions.get(Axis.ATTACHMENTS, 0)),
        )

    @property
    @override
    def text_axes(self) -> Mapping[Axis, int]:
        # Components V2 charges all display text to one pool.
        return {Axis.DISPLAY_TEXT: self.total_text}

    @override
    def fits_controls(self, controls: int, rows: int) -> bool:
        # An ActionRow and each of its buttons are all components against one total.
        return controls + rows <= self.total_components

    @property
    @override
    def component_budget(self) -> int:
        return self.total_components


@dataclass(frozen=True, slots=True)
class ClassicLimits(MessageLimits):
    """Hard limits for a pre-Components-V2 message: content, embeds, and action rows."""

    embeds: EmbedLimits = EMBED_LIMITS
    """Per-embed limits are always available in classic mode."""

    # Message-wide budgets.
    content: int = 2000
    """Length of the `content` field. Its own pool: it never borrows from embed text."""
    embed_text: int = 6000
    """Titles, descriptions, field names and values, footers, and author names, added up
    across every embed on the message. Server-enforced only."""
    embed_count: int = 10
    """Embeds per message, which discord.py checks locally."""
    rows: int = 5
    controls: int = 25
    """Interactive components across the message's action rows."""

    @property
    @override
    def capacities(self) -> Mapping[Axis, int]:
        return {
            DiscordAxis.CONTENT_TEXT: self.content,
            DiscordAxis.EMBED_TEXT: self.embed_text,
            DiscordAxis.EMBEDS: self.embed_count,
            Axis.ROWS: self.rows,
            Axis.CONTROLS: self.controls,
            Axis.ATTACHMENTS: self.attachments,
        }

    @override
    def with_capacities(self, reductions: Mapping[Axis, int]) -> Self:
        return replace(
            self,
            content=max(0, self.content - reductions.get(DiscordAxis.CONTENT_TEXT, 0)),
            embed_text=max(0, self.embed_text - reductions.get(DiscordAxis.EMBED_TEXT, 0)),
            embed_count=max(0, self.embed_count - reductions.get(DiscordAxis.EMBEDS, 0)),
            rows=max(0, self.rows - reductions.get(Axis.ROWS, 0)),
            controls=max(0, self.controls - reductions.get(Axis.CONTROLS, 0)),
            attachments=max(0, self.attachments - reductions.get(Axis.ATTACHMENTS, 0)),
        )

    @property
    @override
    def text_axes(self) -> Mapping[Axis, int]:
        return {DiscordAxis.CONTENT_TEXT: self.content, DiscordAxis.EMBED_TEXT: self.embed_text}

    @override
    def fits_controls(self, controls: int, rows: int) -> bool:
        return controls <= self.controls and rows <= self.rows

    @property
    @override
    def component_budget(self) -> int:
        return self.controls


LIMITS = V2Limits()
"""The Components V2 limits currently enforced by Discord."""

CLASSIC_LIMITS = ClassicLimits()
"""The classic-message limits currently enforced by Discord."""
