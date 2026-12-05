"""Direct Slack realization rules; no HTML planning or HTML scene is involved."""

from dataclasses import dataclass, replace
from datetime import datetime

from squid_i18n import tree
from squid_ui.authoring.presentations import FidelityEffect, SemanticRef
from squid_ui.content.assets import Asset
from squid_ui.content.entity import ConversationType, EntityType
from squid_ui.content.text import resolve_text
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.slack import scene
from squid_ui.ext.slack.audit import BlockAudit, LimitExceeded, Problem, block_texts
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
from squid_ui.planning.resources import EMPTY_COST, ResourceCost, ResourceIdentity
from squid_ui.target_types import Capability


def _plain(nodes: tuple[tree.Node, ...]) -> str | None:
    parts: list[str] = []
    for node in nodes:
        match node.kind:
            case "text":
                parts.append(node.content)
            case "inline" | "sequence":
                child = _plain(node.children)
                if child is None:
                    return None
                parts.append(child)
            case "softbreak" | "hardbreak":
                parts.append("\n")
            case _:
                return None
    return "".join(parts)


def _mrkdwn(nodes: tuple[tree.Node, ...]) -> str | None:
    """Encode supported inline structure without treating literal punctuation as markup."""
    parts: list[str] = []
    for node in nodes:
        if node.kind == "text":
            if any(marker in node.content for marker in ("*", "_", "~", "`")):
                return None
            parts.append(node.content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        elif node.kind in ("softbreak", "hardbreak"):
            parts.append("\n")
        elif node.kind == "code_inline":
            if "`" in node.content:
                return None
            parts.append("`" + node.content + "`")
        else:
            children = _mrkdwn(node.children)
            if children is None:
                return None
            if node.kind in ("inline", "sequence"):
                parts.append(children)
            elif node.kind in ("strong", "em", "s"):
                marker = {"strong": "*", "em": "_", "s": "~"}[node.kind]
                parts.append(marker + children + marker)
            elif node.kind == "link":
                url = dict(node.attrs).get("href", "")
                if not tree.valid_link(url) or any(char in url for char in ("|", ">", "<")):
                    return None
                parts.append(f"<{url}|{children}>")
            else:
                return None
    return "".join(parts)


@dataclass(frozen=True, slots=True)
class SlackCompositionRules[RenderTargetT, ContextT, BodyT: scene.SlackBody]:
    """Realize semantic offers as Block Kit blocks for one Slack surface."""

    surface: SlackSurface[BodyT]

    def offers(
        self, occurrence: SemanticOccurrence[RenderTargetT, ContextT], context: PlanningContext
    ) -> (
        tuple[RealizationOffer[RenderTargetT, ContextT, Realization], ...]
        | OfferDiscovery[RenderTargetT, ContextT, Realization]
    ):
        if not self.surface.admits(occurrence.graph.units[occurrence.reference].value):
            return ()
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
            ),
        )
        offers = discovered.offers if isinstance(discovered, OfferDiscovery) else discovered
        offers = tuple(self.surface.adapt(offer) for offer in offers)
        return replace(discovered, offers=offers) if isinstance(discovered, OfferDiscovery) else offers

    def evaluate(
        self, candidate: CandidateComposition[RenderTargetT, ContextT, Realization], context: PlanningContext
    ) -> Evaluation[Asset, BodyT]:
        texts: list[str] = []
        scopes: dict[OccurrenceId, ResourceCost] = {}
        violations: list[CandidateViolation] = []
        uses = [SharedUse(ResourceIdentity("attachment", asset.key), asset, EMPTY_COST) for asset in context.assets]
        effects: list[FidelityEffect] = []
        interactions: set[SemanticRef] = set()
        limits = self.surface.limits
        blocks = 0
        prepared_blocks: list[scene.SlackBlock] = []

        def realize(part: CandidateComposition[RenderTargetT, ContextT, Realization]) -> None:
            nonlocal blocks
            context.work.consume()
            identity = part.offer.occurrence.identity
            effects.extend(part.offer.effects)
            if part.offer.interaction:
                interactions.update(part.offer.occurrence.sources)

            def emit(*new: scene.SlackBlock) -> None:
                nonlocal blocks
                prepared_blocks.extend(new)
                blocks += len(new)
                violations.extend(_attributed(identity, BlockAudit(limits).blocks(new)))

            def text(nodes: tuple[tree.Node, ...]) -> str | None:
                value = _plain(nodes)
                if value is None:
                    violations.append(UnsupportedCapability(identity, "rich Slack text"))
                else:
                    texts.append(value)
                return value

            match part.offer.payload:
                case ControlRealization() as control:
                    if (
                        part.offer.form is not None
                        and (inputs := self.surface.form_inputs(part.offer.form, "/".join(identity.path), context))
                        is not None
                    ):
                        emit(*inputs)
                        texts.extend(block_texts(inputs))
                        return
                    if control.disabled:
                        violations.append(UnsupportedCapability(identity, "disabled Slack button"))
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
                                    scene.SlackText(control.label, scene.SlackTextKind.PLAIN, emoji=False),
                                    action=scene.SlackActionRef(control.action, control.mode)
                                    if control.action is not None
                                    else None,
                                    route=scene.SlackRouteRef(control.route) if control.route is not None else None,
                                    url=control.url,
                                    style=style,
                                ),
                            )
                        )
                    )
                    texts.append(control.label)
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
                    if any(not control.entity_type.supports(value.kind) for value in control.default_values):
                        violations.append(ConstraintViolation(identity, "entity select default kind"))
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
                        nodes = tuple(
                            node
                            for index, summary in enumerate(summaries)
                            for node in ((tree.literal("\n"),) if index else ()) + summary.nodes
                        )
                        overview = _mrkdwn(nodes)
                        if overview is None:
                            violations.append(UnsupportedCapability(identity, "Slack item summary text"))
                            overview = ""
                        texts.append(overview)
                        emit(scene.SlackSection(scene.SlackText(overview, scene.SlackTextKind.MARKDOWN)))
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
                    selector = scene.SlackSelect(
                        action=scene.SlackActionRef(control.action, control.mode)
                        if isinstance(control, controls.Select)
                        else None,
                        route=scene.SlackRouteRef(control.route_id)
                        if isinstance(control, controls.RoutedSelect)
                        else None,
                        placeholder=scene.SlackText(control.placeholder, scene.SlackTextKind.PLAIN, emoji=False)
                        if control.placeholder
                        else None,
                        options=options,
                        initial_values=tuple(option.value for option in control.options if option.default),
                        minimum=control.min_values,
                        maximum=control.max_values,
                    )
                    texts.extend(option.label for option in control.options)
                    emit(scene.SlackActions((selector,)))
                    for child in part.children:
                        visit(child)
                case TextSequenceRealization() as sequence:
                    nodes = (
                        *tuple(
                            node
                            for index, item in enumerate(sequence.display_items)
                            for node in (
                                tree.literal(
                                    (
                                        sequence.separator
                                        if index and not item.continuation
                                        else sequence.prefix
                                        if not index
                                        else ""
                                    )
                                    + item.prefix
                                ),
                                *item.nodes,
                            )
                        ),
                        tree.literal(sequence.suffix),
                        *((tree.literal("\n"), *sequence.notice) if sequence.notice else ()),
                    )
                    plain = _plain(nodes)
                    rendered = plain if plain is not None else _mrkdwn(nodes)
                    if rendered is None:
                        violations.append(
                            UnsupportedCapability(identity, "Slack text has no lossless mrkdwn representation")
                        )
                    elif rendered:
                        texts.append(rendered)
                        emit(
                            scene.SlackSection(
                                scene.SlackText(
                                    rendered,
                                    scene.SlackTextKind.PLAIN if plain is not None else scene.SlackTextKind.MARKDOWN,
                                    emoji=False if plain is not None else None,
                                )
                            )
                        )
                    for child in part.children:
                        visit(child)
                case TimeRealization() as time:
                    prefix = _mrkdwn(time.prefix)
                    if prefix is None:
                        violations.append(UnsupportedCapability(identity, "Slack time label markup"))
                    else:
                        display = time.display.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                        if time.timezone is None:
                            token = {
                                "t": "{time}",
                                "T": "{time_secs}",
                                "d": "{date_num}",
                                "D": "{date_long}",
                                "f": "{date_short_pretty} at {time}",
                                "F": "{date_long_pretty} at {time}",
                                "R": "{ago}",
                            }[time.style or "f"]
                            epoch = int(datetime.fromisoformat(time.instant).timestamp())
                            display = f"<!date^{epoch}^{token}|{display}>"
                        else:
                            display = f"`{time.display}`"
                        rendered = prefix + display
                        texts.append(rendered)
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
                        rendered = "```\n" + code + "\n```"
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
                        texts.append(rendered)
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
                            if rendered == "":
                                texts.pop()
                            elif rendered is not None:
                                emit(
                                    scene.SlackSection(
                                        scene.SlackText(rendered, scene.SlackTextKind.PLAIN, emoji=False)
                                    )
                                )
                case ActionsRealization():
                    start = len(prepared_blocks)
                    packed: list[scene.SlackBlock] = []
                    pending: list[scene.SlackButton | scene.SlackSelect] = []
                    size = limits.components.actions_elements

                    def flush() -> None:
                        if pending:
                            packed.append(scene.SlackActions(tuple(pending)))
                            pending.clear()

                    for child in part.children:
                        before = len(prepared_blocks)
                        visit(child)
                        if isinstance(child.offer.payload, ControlRealization):
                            for block in prepared_blocks[before:]:
                                if isinstance(block, scene.SlackActions):
                                    pending.extend(block.elements)
                            if len(pending) == size:
                                flush()
                        else:
                            flush()
                            packed.extend(prepared_blocks[before:])
                    flush()
                    blocks += len(packed) - (len(prepared_blocks) - start)
                    prepared_blocks[start:] = packed
                case RowRealization():
                    start = len(prepared_blocks)
                    for child in part.children:
                        visit(child)
                    group = prepared_blocks[start:]
                    if any(not isinstance(block, scene.SlackActions) for block in group):
                        violations.append(UnsupportedCapability(identity, "non-button Slack action group"))
                    else:
                        elements = tuple(
                            element
                            for block in group
                            if isinstance(block, scene.SlackActions)
                            for element in block.elements
                        )
                        # A row must stay one row; plain actions may wrap.
                        if (
                            isinstance(part.offer.payload, RowRealization)
                            and len(elements) > limits.components.actions_elements
                        ):
                            violations.append(
                                LocalCapacityExceeded(
                                    identity, "actions.elements", len(elements), limits.components.actions_elements
                                )
                            )
                        size = max(1, limits.components.actions_elements)
                        packed = [scene.SlackActions(elements[i : i + size]) for i in range(0, len(elements), size)]
                        prepared_blocks[start:] = packed
                        blocks += len(packed) - len(group)
                case DownloadRealization() as download:
                    label = text(download.label or resolve_text(context.chrome.download, context.localization).nodes)
                    if download.spoiler:
                        violations.append(UnsupportedCapability(identity, "Slack download spoilers"))
                    uses.append(
                        SharedUse(ResourceIdentity("attachment", download.asset.key), download.asset, EMPTY_COST)
                    )
                    emit(
                        scene.SlackActions(
                            (
                                scene.SlackButton(
                                    scene.SlackText(label or "", scene.SlackTextKind.PLAIN),
                                    asset=scene.SlackAssetRef(
                                        download.asset.key, download.asset.name, download.asset.media_type
                                    ),
                                ),
                            )
                        )
                    )
                    if download.description:
                        description = _mrkdwn(download.description)
                        if description is None:
                            violations.append(UnsupportedCapability(identity, "download description markup"))
                        else:
                            texts.append(description)
                            emit(scene.SlackSection(scene.SlackText(description, scene.SlackTextKind.MARKDOWN)))
                case ImageRealization() as media:
                    if isinstance(media.source, Asset) or media.spoiler:
                        violations.append(
                            UnsupportedCapability(identity, "Slack images require public URLs and cannot hide spoilers")
                        )
                    else:
                        texts.append(media.description)
                        emit(scene.SlackImage(media.source, media.description))
                case PanelRealization() as panel:
                    if panel.framed:
                        violations.append(UnsupportedCapability(identity, "Slack panel framing"))
                    for index, child in enumerate(part.children):
                        visit(child)
                        if index == 0 and panel.thumbnail is not None:
                            emit(scene.SlackImage(panel.thumbnail, panel.heading))
                            texts.append(panel.heading)
                case FieldsRealization(notice=notice):
                    for child in part.children:
                        visit(child)
                    if notice:
                        rendered_notice = _mrkdwn(notice)
                        if rendered_notice is None:
                            violations.append(UnsupportedCapability(identity, "Slack spill notice markup"))
                        else:
                            texts.append(rendered_notice)
                            emit(scene.SlackSection(scene.SlackText(rendered_notice, scene.SlackTextKind.MARKDOWN)))
                case FlowRealization():
                    for child in part.children:
                        visit(child)
                case _:
                    violations.append(UnsupportedCapability(identity, type(part.offer.payload).__name__))

        def visit(part: CandidateComposition[RenderTargetT, ContextT, Realization]) -> None:
            before = blocks
            realize(part)
            scopes[part.offer.occurrence.identity] = ResourceCost({SlackAxis.BLOCKS: blocks - before})

        visit(candidate)
        cost = ResourceCost({SlackAxis.BLOCKS: blocks})
        violations.extend(
            CapacityExceeded(candidate.offer.occurrence.identity, axis, used, capacity)
            for axis, used, capacity in cost.over(limits.capacities)
        )
        body = self.surface.body(tuple(prepared_blocks), texts, context)
        violations.extend(_attributed(candidate.offer.occurrence.identity, self.surface.frame_problems(body)))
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
        texts = block_texts(body.blocks)
        if (
            cost != expected.cost
            or body != expected.preparation
            or texts != expected.text
            or (isinstance(body, scene.SlackMessage) and body.text != "\n".join(texts))
        ):
            message = "built Slack composition disagrees with evaluation"
            raise DrawInvariantError(message)


def _attributed(identity: OccurrenceId, problems: list[Problem]) -> list[CandidateViolation]:
    """Report audit problems as violations of the offer that produced the blocks."""
    return [
        LocalCapacityExceeded(identity, problem.name, problem.used, problem.capacity)
        if isinstance(problem, LimitExceeded)
        else ConstraintViolation(identity, problem.message)
        for problem in problems
    ]
