"""Direct Slack realization rules; no HTML planning or HTML scene is involved."""

from dataclasses import dataclass, replace
from html import escape

from squid_i18n import tree
from squid_i18n.text import unix_seconds
from squid_ui.authoring.presentations import FidelityEffect, SemanticRef
from squid_ui.authoring.semantic import TimeStyle
from squid_ui.content.assets import Asset, http_url
from squid_ui.content.entity import ConversationType, EntityType
from squid_ui.content.text import resolve_text
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.slack import scene
from squid_ui.ext.slack.audit import BlockAudit, LimitExceeded, Problem, action_id
from squid_ui.ext.slack.limits import SlackAxis
from squid_ui.ext.slack.surfaces import SlackSurface
from squid_ui.interactions.forms import FormBinding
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


_PLAIN_LEAVES = frozenset({"text", "mention", "emoji", "discord_markup", "timestamp", "softbreak", "hardbreak"})


def _plain(nodes: tuple[tree.Node, ...]) -> str | None:
    parts: list[str] = []
    for node in nodes:
        if node.kind in _PLAIN_LEAVES or node.kind == "command":
            parts.append(tree.plain(node))
        elif node.kind in ("inline", "sequence"):
            child = _plain(node.children)
            if child is None:
                return None
            parts.append(child)
        else:
            return None
    return "".join(parts)


def _mrkdwn(nodes: tuple[tree.Node, ...]) -> str | None:
    """Encode supported inline structure without treating literal punctuation as markup."""
    parts: list[str] = []
    for node in nodes:
        if node.kind in _PLAIN_LEAVES:
            literal = tree.plain(node)
            if any(marker in literal for marker in ("*", "_", "~", "`")):
                return None
            parts.append(escape(literal, quote=False))
        elif node.kind in ("code_inline", "command"):
            code = tree.plain(node) if node.kind == "command" else node.content
            if "`" in code:
                return None
            parts.append("`" + escape(code, quote=False) + "`")
        else:
            children = _mrkdwn(node.children)
            if children is None:
                return None
            # mrkdwn has no underline or small text; underline falls back to italics.
            # It cannot hide spoilers either, so a spoiler falls through to unsupported.
            if node.kind in ("inline", "sequence", "subtext"):
                parts.append(children)
            elif node.kind in ("strong", "em", "u", "s"):
                marker = {"strong": "*", "em": "_", "u": "_", "s": "~"}[node.kind]
                parts.append(marker + children + marker)
            elif node.kind == "link":
                url = dict(node.attrs).get("href", "")
                # Slack interprets relative destinations such as !here or
                # @U123 as notifications when wrapped in angle brackets.
                if http_url(url) is None or any(char in url for char in ("|", ">", "<")):
                    return None
                parts.append(f"<{escape(url, quote=False)}|{children}>")
            else:
                return None
    return "".join(parts)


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
        texts: list[str] = []
        scopes: dict[OccurrenceId, ResourceCost] = {}
        violations: list[CandidateViolation] = []
        uses = [SharedUse.attachment(asset) for asset in context.assets]
        effects: list[FidelityEffect] = []
        interactions: set[SemanticRef] = set()
        limits = self.surface.limits
        prepared_blocks: list[scene.SlackBlock] = []
        inline_form: FormBinding | None = None

        def realize(part: CandidateComposition[RenderTargetT, Realization]) -> None:
            nonlocal inline_form
            context.work.consume()
            identity = part.offer.occurrence.identity
            effects.extend(part.offer.effects)
            if part.offer.interaction:
                interactions.update(part.offer.occurrence.sources)

            def emit(*new: scene.SlackBlock) -> None:
                prepared_blocks.extend(new)
                texts.extend(_block_texts(new, context))
                violations.extend(_attributed(identity, BlockAudit(limits).blocks(new)))

            def text(nodes: tuple[tree.Node, ...]) -> str | None:
                value = _plain(nodes)
                if value is None:
                    violations.append(UnsupportedCapability(identity, "rich Slack text"))
                return value

            def sections(sequence: TextSequenceRealization) -> None:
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
                        *((tree.literal("\n"), *sequence.notice) if sequence.notice else ()),
                    )
                    plain = _plain(nodes)
                    rendered = plain if plain is not None else _mrkdwn(nodes)
                    # A menu of 100 valid options can exceed a single section.
                    # Split only between rows, preserving markup within each one.
                    if (
                        (rendered is None or len(rendered) > limits.components.section_text)
                        and sequence.separator == "\n"
                        and len(items) > 1
                    ):
                        context.work.consume()
                        middle = len(items) // 2
                        pending.append(replace(sequence, items=items[middle:], prefix=""))
                        pending.append(replace(sequence, items=items[:middle], suffix="", notice=()))
                    elif rendered is None:
                        violations.append(
                            UnsupportedCapability(identity, "Slack text has no lossless mrkdwn representation")
                        )
                    elif rendered:
                        kind = scene.SlackTextKind.PLAIN if plain is not None else scene.SlackTextKind.MARKDOWN
                        emit(
                            scene.SlackSection(
                                scene.SlackText(rendered, kind, emoji=False if plain is not None else None)
                            )
                        )

            match part.offer.payload:
                case ControlRealization() as control:
                    if (
                        part.offer.form is not None
                        and (inputs := self.surface.form_inputs(part.offer.form, "/".join(identity.path), context))
                        is not None
                    ):
                        inline_form = part.offer.form
                        emit(*inputs)
                        return
                    if control.disabled:
                        violations.append(UnsupportedCapability(identity, "disabled Slack button"))
                    caption = control.label
                    if control.current or control.selected:
                        caption += " · " + resolve_text(context.chrome.selected, context.localization).plain()
                    style = (
                        scene.SlackButtonStyle.DANGER
                        if control.style == ActionStyle.DANGER
                        else scene.SlackButtonStyle.PRIMARY
                        if control.style in (ActionStyle.PRIMARY, ActionStyle.SUCCESS)
                        else scene.SlackButtonStyle.DEFAULT
                    )
                    emit(
                        scene.SlackActions(
                            (
                                scene.SlackButton(
                                    scene.SlackText(caption, scene.SlackTextKind.PLAIN, emoji=False),
                                    *_references(control.destination),
                                    style=style,
                                ),
                            )
                        )
                    )
                case EntityRealization(node=control):
                    if Capability.ACTIONS_ENTITY not in context.capabilities:
                        violations.append(UnsupportedCapability(identity, "native entity discovery"))
                    supported_conversations = frozenset(
                        (
                            ConversationType.WORKSPACE_PUBLIC,
                            ConversationType.WORKSPACE_PRIVATE,
                            ConversationType.DIRECT,
                            ConversationType.GROUP_DIRECT,
                        )
                    )
                    if control.entity_type not in (EntityType.USER, EntityType.CONVERSATION):
                        violations.append(
                            UnsupportedCapability(identity, f"Slack {control.entity_type.value} discovery")
                        )
                    if not set(control.conversation_types) <= supported_conversations:
                        violations.append(UnsupportedCapability(identity, "Slack conversation family"))
                    selector = scene.SlackSelect(
                        action=scene.SlackActionRef(control.action, control.mode),
                        kind=scene.SlackSelectKind.CONVERSATIONS
                        if control.entity_type == EntityType.CONVERSATION
                        else scene.SlackSelectKind.USERS,
                        placeholder=scene.SlackText(control.placeholder, scene.SlackTextKind.PLAIN, emoji=False)
                        if control.placeholder
                        else None,
                        initial_values=tuple(str(value.id) for value in control.default_values),
                        conversation_types=control.conversation_types,
                        minimum=control.min_values,
                        maximum=control.max_values,
                    )
                    emit(scene.SlackActions((selector,)))
                case SelectRealization(node=control, summaries=summaries):
                    if summaries is not None:
                        sections(TextSequenceRealization(summaries))
                    if control.disabled:
                        violations.append(UnsupportedCapability(identity, "disabled Slack select"))
                    options = tuple(
                        scene.SlackOption(
                            scene.SlackText(option.label, scene.SlackTextKind.PLAIN, emoji=False),
                            option.value,
                            scene.SlackText(option.description, scene.SlackTextKind.PLAIN, emoji=False)
                            if option.description is not None
                            else None,
                        )
                        for option in control.options
                    )
                    action, route, _ = _references(control.destination)
                    selector = scene.SlackSelect(
                        action=action,
                        route=route,
                        placeholder=scene.SlackText(control.placeholder, scene.SlackTextKind.PLAIN, emoji=False)
                        if control.placeholder
                        else None,
                        options=options,
                        initial_values=tuple(option.value for option in control.options if option.default),
                        minimum=control.min_values,
                        maximum=control.max_values,
                    )
                    emit(scene.SlackActions((selector,)))
                    for child in part.children:
                        visit(child)
                case TextSequenceRealization() as sequence:
                    sections(sequence)
                    for child in part.children:
                        visit(child)
                case TimeRealization() as time:
                    prefix = _mrkdwn(time.prefix)
                    if prefix is None:
                        violations.append(UnsupportedCapability(identity, "Slack time label markup"))
                    else:
                        display = escape(time.display, quote=False)
                        if time.timezone is None:
                            token = _DATE_TOKENS[time.style or TimeStyle.SHORT_DATETIME]
                            epoch = unix_seconds(time.instant)
                            display = f"<!date^{epoch}^{token}|{display}>"
                        else:
                            display = f"`{time.display}`"
                        rendered = prefix + display
                        emit(scene.SlackSection(scene.SlackText(rendered, scene.SlackTextKind.MARKDOWN)))
                case TextRealization() as payload:
                    nodes = payload.visible_nodes
                    if payload.shortening is not None and not nodes:
                        return
                    plain = _plain(nodes)
                    rendered = plain if plain is not None else _mrkdwn(nodes)
                    kind = scene.SlackTextKind.PLAIN if plain is not None else scene.SlackTextKind.MARKDOWN
                    if payload.role == "heading":
                        if plain is None:
                            violations.append(UnsupportedCapability(identity, "Slack headers require plain text"))
                    elif payload.role == "code":
                        code = "".join(tree.plain(node) for node in nodes)
                        if "```" in code:
                            violations.append(UnsupportedCapability(identity, "embedded Slack code fence"))
                        rendered = "```\n" + escape(code, quote=False) + "\n```"
                        kind = scene.SlackTextKind.MARKDOWN
                    elif payload.role == "quote":
                        quoted = _mrkdwn(nodes)
                        rendered = (
                            "\n".join("> " + line for line in quoted.splitlines()) if quoted is not None else None
                        )
                        kind = scene.SlackTextKind.MARKDOWN
                    if rendered is None:
                        violations.append(
                            UnsupportedCapability(identity, "Slack text has no lossless mrkdwn representation")
                        )
                    elif rendered:
                        value = scene.SlackText(
                            rendered, kind, emoji=False if kind == scene.SlackTextKind.PLAIN else None
                        )
                        emit(
                            scene.SlackHeader(value)
                            if payload.role == "heading"
                            else scene.SlackContext((value,))
                            if payload.role == "note"
                            else scene.SlackSection(value)
                        )
                case TableRealization() as table:
                    context.work.consume(len(table.columns) + sum(1 + len(row.cells) for row in table.rows))
                    if table.form == TableForm.NATIVE:
                        prepared_rows: list[tuple[scene.SlackText, ...]] = []
                        for row in (table.columns, *(row.cells for row in table.rows)):
                            cells: list[scene.SlackText] = []
                            for cell in row:
                                value = text(cell.nodes)
                                if value is not None:
                                    cells.append(scene.SlackText(value, scene.SlackTextKind.PLAIN, emoji=False))
                            prepared_rows.append(tuple(cells))
                        emit(scene.SlackTable(tuple(prepared_rows)))
                    else:
                        for nodes in record_text(table):
                            rendered = text(nodes)
                            if rendered:
                                emit(
                                    scene.SlackSection(
                                        scene.SlackText(rendered, scene.SlackTextKind.PLAIN, emoji=False)
                                    )
                                )
                case ActionsRealization():
                    start = len(prepared_blocks)
                    packed: list[scene.SlackBlock] = []
                    pending: list[scene.SlackButton | scene.SlackSelect] = []
                    identifiers: set[str] = set()
                    size = limits.components.actions_elements

                    def flush() -> None:
                        if pending:
                            packed.append(scene.SlackActions(tuple(pending)))
                            pending.clear()
                            identifiers.clear()

                    for child in part.children:
                        before = len(prepared_blocks)
                        visit(child)
                        for block in prepared_blocks[before:]:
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
                    prepared_blocks[start:] = packed
                case RowRealization():
                    start = len(prepared_blocks)
                    for child in part.children:
                        visit(child)
                    group = prepared_blocks[start:]
                    if any(not isinstance(block, scene.SlackActions) for block in group):
                        violations.append(UnsupportedCapability(identity, "non-button Slack action group"))
                    elif group:
                        elements = tuple(
                            element
                            for block in group
                            if isinstance(block, scene.SlackActions)
                            for element in block.elements
                        )
                        # A fixed row cannot wrap. Audit the combined block as well as each control.
                        row = scene.SlackActions(elements)
                        violations.extend(_attributed(identity, BlockAudit(limits).blocks((row,))))
                        prepared_blocks[start:] = [row]
                case DownloadRealization() as download:
                    label = text(download.label) or ""
                    if not label.strip():
                        label = resolve_text(context.chrome.download, context.localization).plain()
                    if download.spoiler:
                        violations.append(UnsupportedCapability(identity, "Slack download spoilers"))
                    uses.append(SharedUse.attachment(download.asset))
                    emit(
                        scene.SlackActions(
                            (
                                scene.SlackButton(
                                    scene.SlackText(label, scene.SlackTextKind.PLAIN),
                                    asset=scene.Asset.from_source(download.asset),
                                ),
                            )
                        )
                    )
                    if download.description:
                        description = _mrkdwn(download.description)
                        if description is None:
                            violations.append(UnsupportedCapability(identity, "download description markup"))
                        else:
                            emit(scene.SlackSection(scene.SlackText(description, scene.SlackTextKind.MARKDOWN)))
                case ImageRealization() as media:
                    if isinstance(media.source, Asset) or media.spoiler:
                        violations.append(
                            UnsupportedCapability(identity, "Slack images require public URLs and cannot hide spoilers")
                        )
                    else:
                        emit(scene.SlackImage(media.source, media.description))
                case PanelRealization() as panel:
                    if panel.framed:
                        violations.append(UnsupportedCapability(identity, "Slack panel framing"))
                    for index, child in enumerate(part.children):
                        visit(child)
                        if index == 0 and panel.thumbnail is not None:
                            emit(scene.SlackImage(panel.thumbnail, panel.heading))
                case FieldsRealization(notice=notice):
                    for child in part.children:
                        visit(child)
                    if notice:
                        rendered_notice = _mrkdwn(notice)
                        if rendered_notice is None:
                            violations.append(UnsupportedCapability(identity, "Slack spill notice markup"))
                        else:
                            emit(scene.SlackSection(scene.SlackText(rendered_notice, scene.SlackTextKind.MARKDOWN)))
                case DividerRealization():
                    emit(scene.SlackDivider())
                case FlowRealization():
                    for child in part.children:
                        visit(child)
                case _:
                    violations.append(UnsupportedCapability(identity, type(part.offer.payload).__name__))

        def visit(part: CandidateComposition[RenderTargetT, Realization]) -> None:
            before = len(prepared_blocks)
            realize(part)
            scopes[part.offer.occurrence.identity] = ResourceCost({SlackAxis.BLOCKS: len(prepared_blocks) - before})

        visit(candidate)
        cost = ResourceCost({SlackAxis.BLOCKS: len(prepared_blocks)})
        violations.extend(
            CapacityExceeded(candidate.offer.occurrence.identity, axis, used, capacity)
            for axis, used, capacity in cost.over(limits.capacities)
        )
        body = self.surface.body(tuple(prepared_blocks), texts, context, inline_form)
        violations.extend(_attributed(candidate.offer.occurrence.identity, self.surface.frame_audit(body).problems))
        return Evaluation(
            cost,
            resources=SharedResources.combine(uses),
            violations=tuple(violations),
            effects=tuple(effects),
            interactions=frozenset(interactions),
            preparation=body,
            text=tuple(texts),
            resource_axes=frozenset({SlackAxis.BLOCKS}),
            scoped_costs=scopes,
        )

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


def _block_texts(blocks: tuple[scene.SlackBlock, ...], context: PlanningContext) -> tuple[str, ...]:
    """Describe each block in reading order for Slack's mrkdwn fallback."""
    texts: list[str] = []
    chrome = context.chrome

    def visit(node: object) -> None:
        match node:
            case scene.SlackText(content=value, kind=kind):
                texts.append(escape(value, quote=False) if kind is scene.SlackTextKind.PLAIN else value)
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
                    marker = " · " + resolve_text(chrome.selected, context.localization).plain() if selected else ""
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
                        texts.append(escape(resolve_text(prompt, context.localization).plain(), quote=False))
                    if values:
                        count = chrome.multi_choice_selected(len(values))
                        texts.append(escape(resolve_text(count, context.localization).plain(), quote=False))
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
        case controls.Route(route_id):
            return None, scene.SlackRouteRef(route_id), None
        case controls.Url(url):
            return None, None, url
