"""Direct Slack realization rules; no HTML planning or HTML scene is involved."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from html import escape

from squid_i18n import tree
from squid_i18n.text import unix_seconds
from squid_ui.authoring.presentations import FidelityEffect, SemanticRef
from squid_ui.authoring.semantic import TimeStyle
from squid_ui.content.assets import Asset
from squid_ui.content.emoji import emoji_label
from squid_ui.content.entity import ConversationType, EntityType
from squid_ui.content.text import Text, trim
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.slack import scene
from squid_ui.ext.slack._text import mrkdwn, notification, spans, unstyled
from squid_ui.ext.slack.audit import BlockAudit, LimitExceeded, Problem, action_id
from squid_ui.ext.slack.limits import SlackAxis
from squid_ui.ext.slack.surfaces import SlackSurface
from squid_ui.palette import ActionStyle
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    CandidateComposition,
    CandidateViolation,
    CapacityExceeded,
    ConstraintViolation,
    Evaluation,
    LocalCapacityExceeded,
    OccurrenceId,
    OfferDiscovery,
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
    SharedResources,
    SharedUse,
    UnsupportedCapability,
)
from squid_ui.planning.offers import OfferPolicy, semantic_offers
from squid_ui.planning.realizations import (
    ActionsRealization,
    ControlRealization,
    DividerRealization,
    DownloadRealization,
    EntityRealization,
    FieldsRealization,
    FlowRealization,
    ImageRealization,
    PanelRealization,
    Realization,
    RowRealization,
    SelectRealization,
    TableForm,
    TableRealization,
    TextRealization,
    TextSequenceRealization,
    TimeRealization,
    record_text,
)
from squid_ui.planning.resources import ResourceCost
from squid_ui.planning.separable_regions import regions_are_separable
from squid_ui.routing import RouteRef
from squid_ui.selectors.tree import scene_children
from squid_ui.target_types import Capability

# Slack's <!date> tokens nearest to each portable style.
_DATE_TOKENS = {
    TimeStyle.SHORT_TIME: "{time}",
    TimeStyle.LONG_TIME: "{time_secs}",
    TimeStyle.SHORT_DATE: "{date_num}",
    TimeStyle.LONG_DATE: "{date_long}",
    TimeStyle.SHORT_DATETIME: "{date_short_pretty} at {time}",
    TimeStyle.FULL: "{date_long_pretty} at {time}",
    TimeStyle.SHORT_NUMERIC: "{date_num} {time}",
    TimeStyle.LONG_NUMERIC: "{date_num} {time_secs}",
    TimeStyle.RELATIVE: "{ago}",
}


@dataclass(frozen=True, slots=True)
class SlackCompositionRules[RenderTargetT, BodyT: scene.SlackBody]:
    """Realize semantic offers as Block Kit blocks for one Slack surface."""

    surface: SlackSurface[BodyT]

    def offers(
        self, occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext
    ) -> OfferDiscovery[RenderTargetT, Realization]:
        if not self.surface.admits(occurrence.graph.units[occurrence.reference].value):
            return OfferDiscovery.of(())
        components = self.surface.limits.components
        discovered = semantic_offers(
            occurrence,
            context,
            OfferPolicy(
                table_forms=(TableForm.NATIVE, TableForm.RECORDS),
                panels=False,
                disabled_controls=False,
                text_limit=components.section_text,
                heading_limit=components.header_text,
                row_controls=components.actions_elements,
                select_options_per_page=components.select_options or None,
            ),
        )
        discovery = OfferDiscovery.of(discovered)
        return replace(discovery, offers=tuple(self.surface.adapt(offer) for offer in discovery.offers))

    def evaluate(
        self, candidate: CandidateComposition[RenderTargetT, Realization], context: PlanningContext
    ) -> Evaluation[Asset, BodyT]:
        return _SlackEvaluation[RenderTargetT, BodyT](self.surface, context).evaluate(candidate)

    def separates_regions(self, root: CandidateComposition[RenderTargetT, Realization]) -> bool:
        return regions_are_separable(root)

    def build(self, preparation: BodyT, context: PlanningContext) -> BodyT:
        context.work.consume()
        return preparation

    def validate(self, body: BodyT, expected: Evaluation[Asset, BodyT], context: PlanningContext) -> None:
        context.work.consume(len(body.blocks))
        if problems := self.surface.audit(body):
            message = f"built Slack composition breaks Block Kit limits: {problems[0].message}"
            raise DrawInvariantError(message)
        cost = ResourceCost({SlackAxis.BLOCKS: len(body.blocks)})
        texts = _block_texts(body.blocks, context)
        if (
            cost != expected.cost
            or body != expected.preparation
            or texts != expected.text
            or (isinstance(body, scene.SlackMessage) and body.text != "\n".join(texts))
        ):
            message = "built Slack composition disagrees with evaluation"
            raise DrawInvariantError(message)


class _SlackEvaluation[RenderTargetT, BodyT: scene.SlackBody]:
    """Realizes one candidate as blocks for a Slack surface, collecting costs, uses, and violations."""

    def __init__(self, surface: SlackSurface[BodyT], context: PlanningContext) -> None:
        self.surface = surface
        self.context = context
        self.limits = surface.limits
        self.texts: list[str] = []
        self.scopes: dict[OccurrenceId, ResourceCost] = {}
        self.violations: list[CandidateViolation] = []
        self.uses = [SharedUse.attachment(asset) for asset in context.assets]
        self.effects: list[FidelityEffect] = []
        self.interactions: set[SemanticRef] = set()
        self.prepared_blocks: list[scene.SlackBlock] = []
        self.inline_form: RealizationOffer[RenderTargetT, Realization] | None = None

    def evaluate(self, candidate: CandidateComposition[RenderTargetT, Realization]) -> Evaluation[Asset, BodyT]:
        self._visit(candidate)
        identity = candidate.offer.occurrence.identity
        cost = ResourceCost({SlackAxis.BLOCKS: len(self.prepared_blocks)})
        self.violations.extend(
            CapacityExceeded(identity, axis, used, capacity)
            for axis, used, capacity in cost.over(self.limits.capacities)
        )
        body = self.surface.body(tuple(self.prepared_blocks), self.texts, self.context, self.inline_form)
        self.violations.extend(_attributed(identity, self.surface.frame_audit(body).problems))
        return Evaluation(
            cost,
            resources=SharedResources.combine(self.uses),
            violations=tuple(self.violations),
            effects=tuple(self.effects),
            interactions=frozenset(self.interactions),
            preparation=body,
            text=tuple(self.texts),
            resource_axes=frozenset({SlackAxis.BLOCKS}),
            scoped_costs=self.scopes,
        )

    def _visit(self, part: CandidateComposition[RenderTargetT, Realization]) -> None:
        before = len(self.prepared_blocks)
        self._realize(part)
        self.scopes[part.offer.occurrence.identity] = ResourceCost(
            {SlackAxis.BLOCKS: len(self.prepared_blocks) - before}
        )

    def _visit_all(self, parts: Sequence[CandidateComposition[RenderTargetT, Realization]]) -> None:
        for part in parts:
            self._visit(part)

    def _emit(self, identity: OccurrenceId, *new: scene.SlackBlock) -> None:
        self.prepared_blocks.extend(new)
        self.texts.extend(_block_texts(new, self.context))
        self.violations.extend(_attributed(identity, BlockAudit(self.limits).blocks(new)))

    def _spans(self, identity: OccurrenceId, nodes: tuple[tree.Node, ...]) -> tuple[scene.SlackSpan, ...]:
        value = spans(nodes)
        if value is None:
            self.violations.append(UnsupportedCapability(identity, "Slack cannot show this text structure"))
        return value or ()

    def _text(self, identity: OccurrenceId, nodes: tuple[tree.Node, ...]) -> str | None:
        value = unstyled(self._spans(identity, nodes))
        if value is None:
            self.violations.append(UnsupportedCapability(identity, "rich Slack text"))
        return value

    def _prose(self, identity: OccurrenceId, value: tuple[scene.SlackSpan, ...]) -> None:
        """Show text in a plain section, or in rich text when it has styles or links."""
        if not value:
            return
        plain = unstyled(value)
        self._emit(
            identity,
            scene.SlackRichText(value)
            if plain is None
            else scene.SlackSection(scene.SlackText(plain, scene.SlackTextKind.PLAIN, emoji=False)),
        )

    def _image(self, identity: OccurrenceId, url: str, description: str) -> None:
        # Slack requires alternative text on every image.
        alt = description.strip() or Text(self.context.chrome.image).document(self.context.localization).plain()
        self._emit(identity, scene.SlackImage(url, alt))

    def _sections(self, identity: OccurrenceId, sequence: TextSequenceRealization) -> None:
        pending = [sequence]
        while pending:
            sequence = pending.pop()
            items = sequence.display_items
            nodes = (
                *tuple(
                    node
                    for index, item in enumerate(items)
                    for node in (
                        tree.literal((sequence.separator if index else sequence.prefix) + item.prefix),
                        *item.nodes,
                    )
                ),
                tree.literal(sequence.suffix),
                *((tree.literal("\n"),) if items and sequence.notice else ()),
                *sequence.notice,
            )
            value = self._spans(identity, nodes)
            # A menu of 100 valid options can exceed a single section. Split only between rows.
            if (
                sum(len(span.content) for span in value) > self.limits.components.section_text
                and sequence.separator == "\n"
                and len(items) > 1
            ):
                self.context.work.consume()
                middle = len(items) // 2
                pending.append(replace(sequence, items=items[middle:], prefix=""))
                pending.append(replace(sequence, items=items[:middle], suffix="", notice=()))
            else:
                self._prose(identity, value)

    def _realize(self, part: CandidateComposition[RenderTargetT, Realization]) -> None:
        self.context.work.consume()
        identity = part.offer.occurrence.identity
        self.effects.extend(part.offer.effects)
        if part.offer.interaction:
            self.interactions.update(part.offer.occurrence.sources)

        match part.offer.payload:
            case ControlRealization() as control:
                if (
                    part.offer.form is not None
                    and (inputs := self.surface.form_inputs(part.offer.form, "/".join(identity.path), self.context))
                    is not None
                ):
                    self.inline_form = part.offer
                    self._emit(identity, *inputs)
                    return
                if control.disabled:
                    self.violations.append(UnsupportedCapability(identity, "disabled Slack button"))
                caption = control.label
                limit = self.limits.components.button_label
                if (control.current or control.selected) and len(caption) <= limit:
                    marker = " · " + Text(self.context.chrome.selected).document(self.context.localization).plain()
                    caption = trim(caption, limit - len(marker)) + marker
                caption = emoji_label(caption, control.emoji, limit=limit)
                style = (
                    scene.SlackButtonStyle.DANGER
                    if control.style == ActionStyle.DANGER
                    else scene.SlackButtonStyle.PRIMARY
                    if control.style in (ActionStyle.PRIMARY, ActionStyle.SUCCESS)
                    else scene.SlackButtonStyle.DEFAULT
                )
                self._emit(
                    identity,
                    scene.SlackActions(
                        (
                            scene.SlackButton(
                                scene.SlackText(caption, scene.SlackTextKind.PLAIN, emoji=False),
                                *_references(control.destination),
                                style=style,
                            ),
                        )
                    ),
                )
            case EntityRealization(node=control):
                if Capability.ACTIONS_ENTITY not in self.context.capabilities:
                    self.violations.append(UnsupportedCapability(identity, "native entity discovery"))
                supported_conversations = frozenset(
                    (
                        ConversationType.WORKSPACE_PUBLIC,
                        ConversationType.WORKSPACE_PRIVATE,
                        ConversationType.DIRECT,
                        ConversationType.GROUP_DIRECT,
                    )
                )
                if control.entity_type not in (EntityType.USER, EntityType.CONVERSATION):
                    self.violations.append(
                        UnsupportedCapability(identity, f"Slack {control.entity_type.value} discovery")
                    )
                if not set(control.conversation_types) <= supported_conversations:
                    self.violations.append(UnsupportedCapability(identity, "Slack conversation family"))
                selector = scene.SlackSelect(
                    action=scene.SlackActionRef(control.action, control.mode),
                    kind=scene.SlackSelectKind.CONVERSATIONS
                    if control.entity_type == EntityType.CONVERSATION
                    else scene.SlackSelectKind.USERS,
                    placeholder=scene.SlackText(
                        trim(control.placeholder, self.limits.components.placeholder),
                        scene.SlackTextKind.PLAIN,
                        emoji=False,
                    )
                    if control.placeholder
                    else None,
                    initial_values=tuple(str(value.id) for value in control.default_values),
                    conversation_types=control.conversation_types,
                    minimum=control.min_values,
                    maximum=control.max_values,
                )
                self._emit(identity, scene.SlackActions((selector,)))
            case SelectRealization(node=control, summaries=summaries):
                if summaries is not None:
                    self._sections(identity, TextSequenceRealization(summaries))
                if control.disabled:
                    self.violations.append(UnsupportedCapability(identity, "disabled Slack select"))
                components = self.limits.components
                options = tuple(
                    scene.SlackOption(
                        scene.SlackText(
                            emoji_label(
                                trim(option.label, components.option_label),
                                option.emoji,
                                limit=components.option_label,
                            ),
                            scene.SlackTextKind.PLAIN,
                            emoji=False,
                        ),
                        option.value,
                        scene.SlackText(
                            trim(option.description, components.option_description),
                            scene.SlackTextKind.PLAIN,
                            emoji=False,
                        )
                        if option.description is not None
                        else None,
                    )
                    for option in control.options
                )
                action, route, _ = _references(control.destination)
                selector = scene.SlackSelect(
                    action=action,
                    route=route,
                    placeholder=scene.SlackText(
                        trim(control.placeholder, self.limits.components.placeholder),
                        scene.SlackTextKind.PLAIN,
                        emoji=False,
                    )
                    if control.placeholder
                    else None,
                    options=options,
                    initial_values=tuple(option.value for option in control.options if option.default),
                    minimum=control.min_values,
                    maximum=control.max_values,
                )
                self._emit(identity, scene.SlackActions((selector,)))
                self._visit_all(part.children)
            case TextSequenceRealization() as sequence:
                self._sections(identity, sequence)
                self._visit_all(part.children)
            case TimeRealization() as time:
                if time.timezone is None:
                    token = _DATE_TOKENS[time.style or TimeStyle.SHORT_DATETIME]
                    shown = scene.SlackSpan(time.display, date=scene.SlackDate(unix_seconds(time.instant), token))
                else:
                    shown = scene.SlackSpan(time.display, code=True)
                self._emit(identity, scene.SlackRichText((*self._spans(identity, time.prefix), shown)))
            case TextRealization() as payload:
                nodes = payload.visible_nodes
                if payload.role == "code":
                    if code := "".join(map(tree.plain, nodes)):
                        shape = scene.SlackRichTextShape.PREFORMATTED
                        self._emit(identity, scene.SlackRichText((scene.SlackSpan(code),), shape))
                    return
                value = self._spans(identity, nodes)
                if not value:
                    return
                plain = unstyled(value)
                if payload.role == "heading" and plain is not None and len(plain) <= self.limits.components.header_text:
                    self._emit(
                        identity, scene.SlackHeader(scene.SlackText(plain, scene.SlackTextKind.PLAIN, emoji=False))
                    )
                elif payload.role == "heading":
                    # A header block takes only short plain text.
                    self._prose(identity, tuple(replace(span, bold=True) for span in value))
                elif payload.role == "quote":
                    self._emit(identity, scene.SlackRichText(value, scene.SlackRichTextShape.QUOTE))
                elif payload.role == "note" and plain is not None:
                    self._emit(
                        identity, scene.SlackContext((scene.SlackText(plain, scene.SlackTextKind.PLAIN, emoji=False),))
                    )
                elif payload.role == "note" and (marked := mrkdwn(value)) is not None:
                    self._emit(identity, scene.SlackContext((scene.SlackText(marked),)))
                else:
                    self._prose(identity, value)
            case TableRealization() as table:
                self.context.work.consume(len(table.columns) + sum(1 + len(row.cells) for row in table.rows))
                if table.form == TableForm.NATIVE:
                    prepared_rows: list[tuple[scene.SlackText, ...]] = []
                    for row in (table.columns, *(row.cells for row in table.rows)):
                        cells: list[scene.SlackText] = []
                        for cell in row:
                            value = self._text(identity, cell.nodes)
                            if value is not None:
                                # Slack rejects the whole message if any cell is empty.
                                cells.append(scene.SlackText(value or " ", scene.SlackTextKind.PLAIN, emoji=False))
                        prepared_rows.append(tuple(cells))
                    self._emit(identity, scene.SlackTable(tuple(prepared_rows)))
                else:
                    for nodes in record_text(table):
                        self._prose(identity, self._spans(identity, nodes))
            case ActionsRealization():
                start = len(self.prepared_blocks)
                packed: list[scene.SlackBlock] = []
                pending: list[scene.SlackButton | scene.SlackSelect] = []
                identifiers: set[str] = set()
                size = self.limits.components.actions_elements

                def flush() -> None:
                    if pending:
                        packed.append(scene.SlackActions(tuple(pending)))
                        pending.clear()
                        identifiers.clear()

                for child in part.children:
                    before = len(self.prepared_blocks)
                    self._visit(child)
                    for block in self.prepared_blocks[before:]:
                        if not isinstance(child.offer.payload, ControlRealization) or not isinstance(
                            block, scene.SlackActions
                        ):
                            flush()
                            packed.append(block)
                            continue
                        for element in block.elements:
                            identifier = action_id(element, len(pending))
                            if identifier in identifiers:
                                flush()
                                identifier = action_id(element)
                            identifiers.add(identifier)
                            pending.append(element)
                            if len(pending) == size:
                                flush()
                flush()
                self.prepared_blocks[start:] = packed
            case RowRealization():
                start = len(self.prepared_blocks)
                self._visit_all(part.children)
                group = self.prepared_blocks[start:]
                if any(not isinstance(block, scene.SlackActions) for block in group):
                    self.violations.append(UnsupportedCapability(identity, "non-button Slack action group"))
                elif group:
                    elements = tuple(
                        element
                        for block in group
                        if isinstance(block, scene.SlackActions)
                        for element in block.elements
                    )
                    # A fixed row cannot wrap. Audit the combined block as well as each control.
                    row = scene.SlackActions(elements)
                    self.violations.extend(_attributed(identity, BlockAudit(self.limits).blocks((row,))))
                    self.prepared_blocks[start:] = [row]
            case DownloadRealization() as download:
                label = self._text(identity, download.label) or ""
                if not label.strip():
                    label = Text(self.context.chrome.download).document(self.context.localization).plain()
                if download.spoiler:
                    self.violations.append(UnsupportedCapability(identity, "Slack download spoilers"))
                self.uses.append(SharedUse.attachment(download.asset))
                self._emit(
                    identity,
                    scene.SlackActions(
                        (
                            scene.SlackButton(
                                scene.SlackText(label, scene.SlackTextKind.PLAIN, emoji=False),
                                asset=scene.Asset.from_source(download.asset),
                            ),
                        )
                    ),
                )
                if download.description:
                    self._prose(identity, self._spans(identity, download.description))
            case ImageRealization() as media:
                if isinstance(media.source, Asset):
                    self.violations.append(UnsupportedCapability(identity, "Slack images require public URLs"))
                elif media.spoiler:
                    # Slack cannot hide an image, but a link button shows no preview.
                    label = Text(self.context.chrome.spoiler).document(self.context.localization).plain()
                    caption = scene.SlackText(label, scene.SlackTextKind.PLAIN, emoji=False)
                    self._emit(identity, scene.SlackActions((scene.SlackButton(caption, url=media.source),)))
                else:
                    self._image(identity, media.source, media.description)
            case PanelRealization() as panel:
                if panel.framed:
                    self.violations.append(UnsupportedCapability(identity, "Slack panel framing"))
                for index, child in enumerate(part.children):
                    self._visit(child)
                    if index == 0 and panel.thumbnail is not None:
                        self._image(identity, panel.thumbnail, panel.heading)
            case FieldsRealization(notice=notice):
                self._visit_all(part.children)
                if notice:
                    self._prose(identity, self._spans(identity, notice))
            case DividerRealization():
                self._emit(identity, scene.SlackDivider())
            case FlowRealization():
                self._visit_all(part.children)
            case _:
                self.violations.append(UnsupportedCapability(identity, type(part.offer.payload).__name__))


def _block_texts(blocks: tuple[scene.SlackBlock, ...], context: PlanningContext) -> tuple[str, ...]:
    """Describe each block in reading order for Slack's mrkdwn fallback."""
    texts: list[str] = []
    chrome = context.chrome

    def visit(node: object) -> None:
        match node:
            case scene.SlackText(content=value, kind=kind):
                texts.append(escape(value, quote=False) if kind is scene.SlackTextKind.PLAIN else value)
            case scene.SlackRichText(spans=value):
                texts.append(notification(value))
            case scene.SlackTable(rows=rows):
                texts.extend(" | ".join(escape(cell.content, quote=False) for cell in row) for row in rows)
            case scene.SlackButton(label=label, url=str(url)):
                visit(label)
                texts.append(escape(url, quote=False))
            case scene.SlackSelect(placeholder=placeholder, initial_values=values, kind=kind, options=options):
                if placeholder is not None:
                    visit(placeholder)
                if kind is scene.SlackSelectKind.STATIC:
                    selected = set(values)
                    marker = " · " + Text(chrome.selected).document(context.localization).plain() if selected else ""
                    for option in options:
                        suffix = marker if option.value in selected else ""
                        texts.append(escape(option.label.content + suffix, quote=False))
                        if option.description is not None:
                            visit(option.description)
                else:
                    # Entity IDs are opaque and can trigger mentions in mrkdwn.
                    if placeholder is None:
                        prompt = (
                            chrome.select_users if kind is scene.SlackSelectKind.USERS else chrome.select_conversations
                        )
                        texts.append(escape(Text(prompt).document(context.localization).plain(), quote=False))
                    if values:
                        count = chrome.multi_choice_selected(len(values))
                        texts.append(escape(Text(count).document(context.localization).plain(), quote=False))
            case _:
                for _, child in scene_children(node):
                    visit(child)
                if isinstance(node, scene.SlackImage):
                    texts.append(escape(node.alt_text, quote=False))

    for block in blocks:
        visit(block)
    return tuple(texts)


def _attributed(identity: OccurrenceId, problems: list[Problem]) -> list[CandidateViolation]:
    """Report audit problems as violations of the offer that produced the blocks."""
    return [
        LocalCapacityExceeded(identity, problem.name, problem.used, problem.capacity)
        if isinstance(problem, LimitExceeded)
        else ConstraintViolation(identity, problem.message)
        for problem in problems
    ]


def _references(
    destination: controls.Destination,
) -> tuple[scene.SlackActionRef | None, scene.SlackRouteRef | None, str | None]:
    """A Slack element's action, route, and URL fields for its destination; only one is set."""
    match destination:
        case controls.Action(key, mode):
            return scene.SlackActionRef(key, mode), None, None
        case RouteRef(route_id):
            return None, scene.SlackRouteRef(route_id), None
        case controls.Url(url):
            return None, None, url
