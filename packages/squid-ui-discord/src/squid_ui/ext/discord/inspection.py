"""Read-only measurement and validation of a host-owned Discord layout.

Before adding a fragment, Squid needs to reserve the space already occupied by its host.
The measure functions return both actual usage and the capacity that planning must leave
alone; those differ when the host owns an indivisible field such as classic content.
The reservation also carries an audit report, so composition can reject an invalid host.

Audits report violations without repairing them. conformance.conform consumes the same
Components V2 audit when a caller permits repairs; nothing here mutates a view.
"""

import hashlib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import discord
from discord.ui.select import BaseSelect
from squid_ui.content.assets import http_url
from squid_ui.errors import ExistingLayoutError, LimitViolationError
from squid_ui.ext.discord.limits import (
    CLASSIC_LIMITS,
    LIMITS,
    Axis,
    ClassicLimits,
    ComponentLimits,
    DiscordAxis,
    V2Limits,
)
from squid_ui.ext.discord.messages.payload import MessageMode, MessagePayload
from squid_ui.ext.discord.native_items import Collapsible, OverflowItem, OverflowMenu
from squid_ui.planning.resources import ResourceCost

type Path = tuple[int, ...]
"""Zero-based child indices from the view root; a section's accessory follows its text children."""


class ViolationCode(StrEnum):
    """What a violation is, independent of how it is worded."""

    TOTAL_COMPONENTS = "total_components"
    TOTAL_TEXT = "total_text"
    ATTACHMENTS = "attachments"
    CUSTOM_ID_LENGTH = "custom_id_length"
    CUSTOM_ID_DUPLICATE = "custom_id_duplicate"
    BUTTON_LABEL = "button_label"
    BUTTON_SHAPE = "button_shape"
    LINK_URL = "link_url"
    SELECT_PLACEHOLDER = "select_placeholder"
    SELECT_OPTIONS = "select_options"
    SELECT_BOUNDS = "select_bounds"
    OPTION_LABEL = "option_label"
    OPTION_VALUE = "option_value"
    OPTION_DESCRIPTION = "option_description"
    GALLERY_ITEMS = "gallery_items"
    GALLERY_ITEM_DESCRIPTION = "gallery_item_description"
    SECTION_TEXTS = "section_texts"
    COLLAPSIBLE = "collapsible"
    OVERFLOW_MENU = "overflow_menu"
    ROW_BUTTONS = "row_buttons"
    CLASSIC_PAYLOAD = "classic_payload"


@dataclass(frozen=True, slots=True)
class Violation:
    """One limit a view breaks, located and classified."""

    code: ViolationCode
    message: str
    repairable: bool
    path: Path = ()
    item: object | None = None


@dataclass(frozen=True, slots=True)
class CustomIdSite:
    """A non-null custom id and where in the view it lives."""

    custom_id: str
    path: Path


@dataclass(frozen=True, slots=True)
class AuditReport:
    """Every violation found in one view, with no repair applied."""

    violations: tuple[Violation, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.violations

    @property
    def messages(self) -> tuple[str, ...]:
        return tuple(violation.message for violation in self.violations)

    def raise_if_invalid(self) -> None:
        """Raise `LimitViolationError` when anything at all was found."""
        if self.violations:
            raise LimitViolationError(list(self.messages))


@dataclass(frozen=True, slots=True)
class MessageReservation:
    """What a host-owned message already spends, as an immutable planning input."""

    usage: ResourceCost
    """What the host actually spends right now."""
    reserved: ResourceCost
    """What must be withheld from planning, which is not always the same thing.

    They differ wherever a field is all-or-nothing. A classic message has one `content`
    field: if the host set it at all, Squid cannot add to it, so the whole 2,000-character
    slot is withheld however few characters the host actually wrote. Reporting only the
    2,000 would misstate the message's size; reporting only the actual length would let
    planning allocate content Squid has no way to deliver.
    """
    custom_ids: tuple[CustomIdSite, ...]
    components_v2: bool
    report: AuditReport
    mode: MessageMode = MessageMode.COMPONENTS_V2

    @property
    def cost(self) -> ResourceCost:
        """What planning must withhold. The reservation *is* the smaller target."""
        return self.reserved

    @property
    def fingerprint(self) -> str:
        """Digest usage, reservations, custom IDs, and mode for stale-budget detection.

        This does not hash full content: edits preserving these measurements can leave
        the fingerprint unchanged.
        """
        canonical = repr(
            (
                sorted(self.usage.values.items()),
                sorted(self.reserved.values.items()),
                [(site.custom_id, site.path) for site in self.custom_ids],
                self.components_v2,
                self.mode.value,
            )
        )
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]

    def raise_if_invalid(self) -> None:
        """Raise `ExistingLayoutError` when the host was already broken."""
        if not self.report.ok:
            raise ExistingLayoutError(list(self.report.messages))


def _direct_children(item: object) -> Sequence[Any] | None:
    """Public direct children of one item, matching `walk_children` order."""
    children = getattr(item, "children", None)
    if children is None:
        return None
    if isinstance(item, discord.ui.Section):
        # `Section.walk_children` yields the accessory last, and its component count includes it.
        return (*children, item.accessory)
    return children


def _walk(items: Sequence[Any], prefix: Path = ()) -> Iterator[tuple[Any, Path]]:
    for index, item in enumerate(items):
        path = (*prefix, index)
        yield item, path
        children = _direct_children(item)
        if children is not None:
            yield from _walk(children, path)


def cost(*items: discord.ui.Item[Any]) -> ResourceCost:
    """Cost items a view does not contain yet, so a caller can reserve for them.

    The single definition of what a component costs: the item, every descendant, and the
    display text they carry. A target's native-item adapter measures through here too.
    Limit-independent, which is why it takes none.
    """
    components = 0
    text = 0
    for item in items:
        for child, _ in _walk((item,)):
            components += 1
            if isinstance(child, discord.ui.TextDisplay):
                text += len(child.content)
    return ResourceCost({Axis.COMPONENTS: components, Axis.DISPLAY_TEXT: text})


def measure(
    host: MessagePayload | discord.ui.LayoutView | discord.ui.View,
    *,
    attachments: int = 0,
) -> MessageReservation:
    """Measure a host payload or view without changing it.

    attachments counts host files beyond any assets already in a MessagePayload.
    A bare View accounts for controls only; include its content and embeds in a
    MessagePayload when reserving space for a complete classic message.
    """
    if isinstance(host, MessagePayload):
        if host.mode is MessageMode.CLASSIC:
            return measure_classic(host, attachments=attachments)
        return _measure_v2(host.layout, attachments=attachments + len(host.assets))
    if isinstance(host, discord.ui.LayoutView):
        return _measure_v2(host, attachments=attachments)
    if isinstance(host, discord.ui.View):
        # A bare classic view is controls and nothing else: it says nothing about the
        # content or embeds the same message may also carry.
        return measure_classic(MessagePayload.classic(view=host), attachments=attachments)
    message = f"Expected a MessagePayload, LayoutView, or View, got {type(host).__name__}"
    raise TypeError(message)


def effective_rows(view: discord.ui.View) -> tuple[int, ...]:
    """The row index discord.py actually assigned each child, in child order.

    No public API exposes this: `Item.row` is what the author *asked* for and is `None`
    whenever they did not ask, while `_ViewWeights` decides where the item really lands.
    Contributing after a host's controls needs the real answer, so this reads the private
    state and immediately cross-checks it against the serialized payload — if the number of
    distinct assigned rows ever stops matching the number of action rows discord.py emits,
    that assumption has broken and this raises instead of placing items wrongly.
    """
    assigned = tuple(getattr(item, "_rendered_row", None) for item in view.children)
    if any(row is None for row in assigned):
        message = "discord.py left a view child without an assigned row; its row weighting has changed"
        raise LimitViolationError([message])
    serialized = sum(1 for component in view.to_components() if component.get("type") == 1)
    if len({*assigned}) != serialized:
        message = (
            f"discord.py assigned {len({*assigned})} distinct rows but serialized {serialized} action rows; "
            "the private row state this reads no longer matches the payload"
        )
        raise LimitViolationError([message])
    return tuple(row for row in assigned if row is not None)


def classic_rows(view: discord.ui.View) -> dict[int, list[int]]:
    """Group child indices in the order discord.py will serialize them."""
    rows: dict[int, list[int]] = {}
    for index, row in enumerate(effective_rows(view)):
        rows.setdefault(row, []).append(index)
    return dict(sorted(rows.items()))


def measure_classic(
    host: MessagePayload,
    *,
    attachments: int = 0,
    limits: ClassicLimits = CLASSIC_LIMITS,
) -> MessageReservation:
    """Measure classic content, embeds, controls, and attachments without mutation.

    attachments is additional to host.assets. Reserve through the last occupied
    row so contributions can follow a host that left gaps in its layout.
    """
    if host.mode is not MessageMode.CLASSIC:
        message = f"Expected a classic payload, got {host.mode.value}"
        raise TypeError(message)
    view = host.view if isinstance(host.view, discord.ui.View) else None

    files = attachments + len(host.assets)
    content = host.content
    problems, embed_text, rows = _inspect_classic(content, host.embeds, view, files, limits)
    children = view.children if view is not None else ()
    custom_ids = tuple(
        CustomIdSite(custom_id, (index,))
        for index, item in enumerate(children)
        if isinstance(custom_id := getattr(item, "custom_id", None), str)
    )
    common = {
        DiscordAxis.EMBED_TEXT: embed_text,
        DiscordAxis.EMBEDS: len(host.embeds),
        Axis.ROWS: len(rows),
        Axis.CONTROLS: len(children),
        Axis.ATTACHMENTS: files,
    }
    usage = ResourceCost({**common, DiscordAxis.CONTENT_TEXT: len(content or "")})
    # All or nothing: a host that set `content` at all owns the whole slot, because a
    # message has one content field and Squid cannot append to someone else's.
    reserved = ResourceCost(
        {
            **common,
            Axis.ROWS: max(rows, default=-1) + 1,
            DiscordAxis.CONTENT_TEXT: limits.content if content is not None else 0,
        }
    )

    return MessageReservation(
        usage=usage,
        reserved=reserved,
        custom_ids=custom_ids,
        components_v2=False,
        report=AuditReport(
            tuple(Violation(ViolationCode.CLASSIC_PAYLOAD, issue, repairable=False) for issue in problems)
        ),
        mode=MessageMode.CLASSIC,
    )


def _measure_v2(
    view: discord.ui.LayoutView,
    *,
    attachments: int = 0,
    limits: V2Limits = LIMITS,
) -> MessageReservation:
    """Measure what `view` already spends, without mutating or repairing it."""

    custom_ids: list[CustomIdSite] = []
    components = 0
    text = 0
    for item, path in _walk(view.children):
        components += 1
        if isinstance(item, discord.ui.TextDisplay):
            text += len(item.content)
        custom_id = getattr(item, "custom_id", None)
        if isinstance(custom_id, str):
            custom_ids.append(CustomIdSite(custom_id, path))

    spent = ResourceCost({Axis.COMPONENTS: components, Axis.DISPLAY_TEXT: text, Axis.ATTACHMENTS: attachments})
    return MessageReservation(
        # Identical for Components V2: every axis it budgets is additive, so what the host
        # spends and what it withholds are the same number.
        usage=spent,
        reserved=spent,
        custom_ids=tuple(custom_ids),
        components_v2=True,
        report=audit(view, attachments=attachments, limits=limits),
        mode=MessageMode.COMPONENTS_V2,
    )


def audit(
    view: discord.ui.LayoutView,
    *,
    attachments: int = 0,
    limits: V2Limits = LIMITS,
) -> AuditReport:
    """Report the structural and size violations covered by this view audit without repairing them."""
    return audit_items(view.children, attachments=attachments, limits=limits)


def audit_items(
    items: Sequence[discord.ui.Item[Any]], *, attachments: int = 0, limits: V2Limits = LIMITS
) -> AuditReport:
    """Audit detached native items without attaching them to a temporary view."""
    violations: list[Violation] = []
    text_total = 0
    seen_ids: dict[str, Path] = {}
    components = 0

    for wrapped, path in _walk(items):
        item = _native_item(wrapped)
        components += 1
        _audit_custom_id(item, path, limits.components, seen_ids, violations)
        match item:
            case discord.ui.TextDisplay():
                text_total += len(item.content)
            case discord.ui.Button() | BaseSelect():
                violations.extend(_audit_control(item, path, limits.components))
            case discord.ui.MediaGallery():
                _audit_gallery(item, path, limits, violations)
            case discord.ui.Thumbnail():
                _audit_media_description(item.description, item, path, limits, violations)
            case discord.ui.Section():
                _audit_section(item, path, limits, violations)
            case OverflowItem():
                violations.extend(_audit_control(item.button, path, limits.components))
            case OverflowMenu():
                violations.extend(
                    Violation(ViolationCode.OVERFLOW_MENU, problem, repairable=False, path=path, item=item)
                    for problem in limits.overflow_problems(item.outline)
                )
            case Collapsible():
                violations.extend(_audit_collapsible(item, path, limits))
            case discord.ui.ActionRow():
                _audit_row(item, path, limits.components, violations)
            case _:
                pass

    # Message-wide budgets are reported after the walk so their counts are final.
    if components > limits.total_components:
        violations.insert(
            0,
            Violation(
                ViolationCode.TOTAL_COMPONENTS,
                f"{components} components exceed {limits.total_components} (not clampable)",
                repairable=False,
            ),
        )
    if text_total > limits.total_text:
        violations.append(
            Violation(
                ViolationCode.TOTAL_TEXT,
                f"total display text {text_total} > {limits.total_text}",
                repairable=True,
            )
        )
    if attachments > limits.attachments:
        violations.append(
            Violation(
                ViolationCode.ATTACHMENTS,
                f"{attachments} attachments exceed {limits.attachments} (not clampable)",
                repairable=False,
            )
        )
    return AuditReport(tuple(violations))


def _audit_custom_id(
    item: object,
    path: Path,
    limits: ComponentLimits,
    seen: dict[str, Path],
    violations: list[Violation],
) -> None:
    custom_id = getattr(item, "custom_id", None)
    if not isinstance(custom_id, str):
        return
    if not 1 <= len(custom_id) <= limits.custom_id:
        violations.append(
            Violation(
                ViolationCode.CUSTOM_ID_LENGTH,
                f"custom id length {len(custom_id)} outside 1-{limits.custom_id} (not clampable): {custom_id[:32]!r}",
                repairable=False,
                path=path,
                item=item,
            )
        )
    if custom_id in seen:
        violations.append(
            Violation(
                ViolationCode.CUSTOM_ID_DUPLICATE,
                f"duplicate custom id {custom_id!r} at {path} and {seen[custom_id]} (not clampable)",
                repairable=False,
                path=path,
                item=item,
            )
        )
    else:
        seen[custom_id] = path


_CONTROL_CODES = {
    "button.label": ViolationCode.BUTTON_LABEL,
    "button.url": ViolationCode.LINK_URL,
    "select.placeholder": ViolationCode.SELECT_PLACEHOLDER,
    "select.options": ViolationCode.SELECT_OPTIONS,
    "select.option.label": ViolationCode.OPTION_LABEL,
    "select.option.value": ViolationCode.OPTION_VALUE,
    "select.option.description": ViolationCode.OPTION_DESCRIPTION,
}


def select_problem(item: BaseSelect, limits: ComponentLimits) -> str | None:
    """Check bounds and defaults without mutating the select."""
    if isinstance(item, discord.ui.Select):
        options = item.options
        return limits.selection_problem(
            item.min_values, item.max_values, sum(option.default for option in options), len(options)
        )
    return limits.selection_problem(item.min_values, item.max_values, len(getattr(item, "default_values", ())))


def _native_item(item: discord.ui.Item[Any]) -> discord.ui.Item[Any]:
    """DynamicItem delegates serialization to its inner control."""
    while isinstance(item, discord.ui.DynamicItem):
        item = item.item
    return item


def _audit_control(item: discord.ui.Button | BaseSelect, path: Path, limits: ComponentLimits) -> Iterator[Violation]:
    def overflow(name: str, used: int, maximum: int) -> Violation:
        code = _CONTROL_CODES[name]
        if code is ViolationCode.LINK_URL:
            return Violation(
                code, f"link URL {used} > {maximum} (not clampable)", repairable=False, path=path, item=item
            )
        if code is ViolationCode.SELECT_OPTIONS:
            return Violation(code, f"{used} select options exceed {maximum}", repairable=True, path=path, item=item)
        label = code.value.replace("_", " ")
        return Violation(code, f"{label} {used} > {maximum}", repairable=True, path=path, item=item)

    if isinstance(item, discord.ui.Button):
        url = item.url if item.style is discord.ButtonStyle.link else None
        if item.style is discord.ButtonStyle.link:
            if problem := limits.link_problem(url):
                yield Violation(ViolationCode.LINK_URL, problem, repairable=False, path=path, item=item)
        elif item.style is not discord.ButtonStyle.premium and item.custom_id is None:
            yield Violation(
                ViolationCode.BUTTON_SHAPE,
                "interactive button is missing its custom id",
                repairable=False,
                path=path,
                item=item,
            )
        for issue in limits.button_overflows(item.label, url):
            yield overflow(*issue)
        if item.style is not discord.ButtonStyle.premium and not item.label and item.emoji is None:
            yield Violation(
                ViolationCode.BUTTON_SHAPE,
                "button needs a label or emoji (not clampable)",
                repairable=False,
                path=path,
                item=item,
            )
        return
    options = item.options if isinstance(item, discord.ui.Select) else []
    if problem := select_problem(item, limits):
        yield Violation(ViolationCode.SELECT_BOUNDS, problem, repairable=False, path=path, item=item)
    for issue in limits.select_overflows(item.placeholder, len(options)):
        yield overflow(*issue)
    for option in options[: limits.select_options]:
        for issue in limits.option_overflows(option.label, option.value, option.description):
            yield overflow(*issue)


def _audit_gallery(gallery: discord.ui.MediaGallery, path: Path, limits: V2Limits, violations: list[Violation]) -> None:
    items = gallery.items
    if len(items) > limits.gallery_items:
        violations.append(
            Violation(
                ViolationCode.GALLERY_ITEMS,
                f"{len(items)} gallery items exceed {limits.gallery_items}",
                repairable=True,
                path=path,
                item=gallery,
            )
        )
    for media_item in items[: limits.gallery_items]:
        _audit_media_description(media_item.description, gallery, path, limits, violations)


def _audit_media_description(
    description: str | None,
    owner: object,
    path: Path,
    limits: V2Limits,
    violations: list[Violation],
) -> None:
    if description is not None and len(description) > limits.gallery_item_description:
        violations.append(
            Violation(
                ViolationCode.GALLERY_ITEM_DESCRIPTION,
                f"media description {len(description)} > {limits.gallery_item_description}",
                repairable=isinstance(owner, discord.ui.MediaGallery),
                path=path,
                item=owner,
            )
        )


def _audit_section(section: discord.ui.Section, path: Path, limits: V2Limits, violations: list[Violation]) -> None:
    # discord.py rejects a fourth child at `add_item`, so this only fires on a view built
    # some other way — `from_message`, or direct list mutation.
    if len(section.children) > limits.section_texts:
        violations.append(
            Violation(
                ViolationCode.SECTION_TEXTS,
                f"{len(section.children)} section children exceed {limits.section_texts} (not clampable)",
                repairable=False,
                path=path,
                item=section,
            )
        )


def _audit_collapsible(collapsible: Collapsible, path: Path, limits: V2Limits) -> Iterator[Violation]:
    def broken(problem: str) -> Violation:
        return Violation(ViolationCode.COLLAPSIBLE, problem, repairable=False, path=path, item=collapsible)

    if not 1 <= len(collapsible.items) <= limits.collapsible_items:
        yield broken(f"{len(collapsible.items)} collapsible items outside 1-{limits.collapsible_items} (not clampable)")
    for item in collapsible.items:
        if not item.label or not item.children:
            yield broken("collapsible items need a label and content (not clampable)")
        for name, used, cap in limits.collapsible_overflows(item.label, item.description):
            yield broken(f"{name} {used} > {cap} (not clampable)")


def _audit_row(row: discord.ui.ActionRow, path: Path, limits: ComponentLimits, violations: list[Violation]) -> None:
    buttons = [child for child in row.children if isinstance(_native_item(child), discord.ui.Button | OverflowMenu)]
    if len(buttons) > limits.row_buttons:
        violations.append(
            Violation(
                ViolationCode.ROW_BUTTONS,
                f"{len(buttons)} buttons in one row exceed {limits.row_buttons} (not clampable)",
                repairable=False,
                path=path,
                item=row,
            )
        )


def audit_classic_payload(
    *,
    content: str | None,
    embeds: Sequence[discord.Embed],
    view: discord.ui.View | None,
    attachments: int = 0,
    limits: ClassicLimits = CLASSIC_LIMITS,
) -> list[str]:
    """Check classic message limits, embed fields, URLs and assigned control rows."""
    problems, _, _ = _inspect_classic(content, embeds, view, attachments, limits)
    return problems


def _inspect_classic(
    content: str | None,
    embeds: Sequence[discord.Embed],
    view: discord.ui.View | None,
    attachments: int,
    limits: ClassicLimits,
) -> tuple[list[str], int, dict[int, list[int]]]:
    """Collect problems and the measurements needed to reserve space for a host."""
    problems: list[str] = []

    if content is not None and len(content) > limits.content:
        problems.append(f"content is {len(content)} characters; the limit is {limits.content}")
    if len(embeds) > limits.embed_count:
        problems.append(f"{len(embeds)} embeds exceed {limits.embed_count}")

    aggregate = 0
    seen_urls: set[str] = set()
    for index, embed in enumerate(embeds):
        aggregate += _audit_embed(embed, index, limits, problems)
        url = embed.url
        if not isinstance(url, str) or not url:
            continue
        if url in seen_urls:
            # Discord renders only the first embed of a repeated URL, so a second one is
            # silently invisible rather than an error — which is worse than an error.
            problems.append(f"embed {index} repeats the URL {url!r}; Discord shows only the first")
        seen_urls.add(url)

    if aggregate > limits.embed_text:
        problems.append(f"embed text totals {aggregate} characters; the limit is {limits.embed_text}")

    rows = classic_rows(view) if view is not None else {}
    if view is not None:
        problems.extend(_audit_view(view, rows, limits))
    if attachments > limits.attachments:
        problems.append(f"{attachments} attachments exceed {limits.attachments}")
    return problems, aggregate, rows


def _audit_embed(embed: discord.Embed, index: int, limits: ClassicLimits, problems: list[str]) -> int:
    """Count text while checking it. len(embed) assumes every field and author is complete."""
    payload: Mapping[str, object] = embed.to_dict()
    total = 0

    def check(value: object, cap: int, what: str, *, required: bool = False) -> None:
        nonlocal total
        if value is None and not required:
            return
        if not isinstance(value, str):
            problems.append(f"embed {index} {what} must be text")
            return
        total += len(value)
        if len(value) > cap:
            problems.append(f"embed {index} {what} is {len(value)} characters; the limit is {cap}")
        if required and not value.strip():
            problems.append(f"embed {index} {what} is empty")

    def nested(key: str) -> Mapping[str, object]:
        value = payload.get(key, {})
        if isinstance(value, dict):
            return value
        problems.append(f"embed {index} {key} must be an object")
        return {}

    footer = nested("footer")
    author = nested("author")
    check(payload.get("title"), limits.embeds.title, "title")
    check(payload.get("description"), limits.embeds.description, "description")
    check(footer.get("text"), limits.embeds.footer, "footer")
    check(author.get("name"), limits.embeds.author, "author name", required="author" in payload)

    fields = payload.get("fields", [])
    if not isinstance(fields, list | tuple):
        problems.append(f"embed {index} fields must be a list")
        fields = []
    if len(fields) > limits.embeds.fields:
        problems.append(f"embed {index} has {len(fields)} fields; the limit is {limits.embeds.fields}")
    for position, field in enumerate(fields):
        if not isinstance(field, dict):
            problems.append(f"embed {index} field {position} must be an object")
            continue
        check(field.get("name"), limits.embeds.field_name, f"field {position} name", required=True)
        check(field.get("value"), limits.embeds.field_value, f"field {position} value", required=True)

    for key, candidate in (
        ("url", embed.url),
        ("image", nested("image").get("url")),
        ("thumbnail", nested("thumbnail").get("url")),
        ("footer icon", footer.get("icon_url")),
        ("author", author.get("url")),
        ("author icon", author.get("icon_url")),
    ):
        if candidate is None and not (key in ("image", "thumbnail") and key in payload):
            continue
        if isinstance(candidate, str) and candidate.startswith("attachment://") and candidate != "attachment://":
            continue
        if not isinstance(candidate, str) or http_url(candidate) is None:
            problems.append(f"embed {index} {key} has an invalid URL")
    return total


def _audit_view(view: discord.ui.View, rows: dict[int, list[int]], limits: ClassicLimits) -> list[str]:
    problems: list[str] = []
    children = [_native_item(child) for child in view.children]
    if len(children) > limits.controls:
        problems.append(f"{len(children)} view children exceed {limits.controls}")

    if len(rows) > limits.rows:
        problems.append(f"{len(rows)} action rows exceed {limits.rows}")
    for index, items in rows.items():
        selects = sum(isinstance(children[position], BaseSelect) for position in items)
        if selects and len(items) > 1:
            problems.append(f"row {index} mixes a select with {len(items) - 1} other controls")
        if selects > 1:
            problems.append(f"row {index} holds {selects} selects; a row holds one")
        if not selects and len(items) > limits.components.row_buttons:
            problems.append(f"row {index} holds {len(items)} buttons; the limit is {limits.components.row_buttons}")

    problems.extend(limits.components.custom_id_problems(getattr(item, "custom_id", None) for item in children))
    for index, item in enumerate(children):
        if isinstance(item, discord.ui.Button | BaseSelect):
            problems.extend(issue.message for issue in _audit_control(item, (index,), limits.components))
    return problems
