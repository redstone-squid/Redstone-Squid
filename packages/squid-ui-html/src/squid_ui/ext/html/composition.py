"""Unbounded HTML realization through the shared composition contract."""

from dataclasses import dataclass, replace

from squid_i18n import tree
from squid_ui.authoring.presentations import FidelityEffect, SemanticRef
from squid_ui.authoring.semantic import Media, MediaDisplay
from squid_ui.content.assets import Asset
from squid_ui.content.text import resolve_text
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.html import scene
from squid_ui.ext.html._forms import HtmlFormRenderer, _attributes, _option
from squid_ui.ext.html._text import html_text
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    CandidateComposition,
    CandidateViolation,
    Evaluation,
    OccurrenceId,
    OfferDiscovery,
    PlanningContext,
    ResourceIdentity,
    SemanticOccurrence,
    SharedResources,
    SharedUse,
    UnsupportedCapability,
)
from squid_ui.planning.offers import OfferPolicy, semantic_offers
from squid_ui.planning.realizations import (
    ActionsRealization,
    ControlRealization,
    DisclosureRealization,
    DividerRealization,
    DownloadRealization,
    EntityRealization,
    FieldsRealization,
    FigureRealization,
    FlowRealization,
    ImageRealization,
    MetricRealization,
    PanelRealization,
    ProgressRealization,
    Realization,
    RowRealization,
    SelectRealization,
    StatusRealization,
    TableForm,
    TableRealization,
    TextRealization,
    TextSequenceRealization,
    TimeRealization,
    record_text,
)
from squid_ui.planning.resources import ResourceCost
from squid_ui.target_types import Axis

_INLINE = frozenset(
    {
        "text",
        "mention",
        "emoji",
        "discord_markup",
        "timestamp",
        "image",
        "inline",
        "sequence",
        "strong",
        "em",
        "s",
        "code_inline",
        "link",
        "softbreak",
        "hardbreak",
        "heading",
        "small",
        "blockquote",
        "fence",
    }
)


def _inline_supported(nodes: tuple[tree.Node, ...], context: PlanningContext) -> bool:
    for node in nodes:
        context.work.consume()
        if node.kind not in _INLINE or not _inline_supported(node.children, context):
            return False
    return True


def _text_leaves(node: scene.HtmlNode) -> tuple[str, ...]:
    match node:
        case scene.HtmlText(content=content):
            return (content,)
        case scene.HtmlElement(children=children):
            return tuple(text for child in children for text in _text_leaves(child))


@dataclass(frozen=True, slots=True)
class HtmlCompositionRules[RenderTargetT]:
    def offers(
        self, occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext
    ) -> OfferDiscovery[RenderTargetT, Realization]:
        return OfferDiscovery.of(
            semantic_offers(
                occurrence,
                context,
                OfferPolicy(table_forms=(TableForm.NATIVE, TableForm.RECORDS), panels=True, character_budgets=True),
            )
        )

    def evaluate(
        self, candidate: CandidateComposition[RenderTargetT, Realization], context: PlanningContext
    ) -> Evaluation[Asset, scene.HtmlBody]:
        texts: list[str] = []
        uses: list[SharedUse[Asset]] = [SharedUse.attachment(asset) for asset in context.assets]
        violations: list[CandidateViolation] = []
        effects: list[FidelityEffect] = []
        interactions: set[SemanticRef] = set()
        scopes: dict[OccurrenceId, ResourceCost] = {}

        def visit(part: CandidateComposition[RenderTargetT, Realization]) -> tuple[scene.HtmlNode, ...]:
            start = len(texts)
            payload = part.offer.payload
            if isinstance(payload, ImageRealization | DownloadRealization) and payload.spoiler:
                # Native disclosure hides the content from assistive technology too.
                label = resolve_text(context.chrome.spoiler, context.localization).plain()
                texts.append(label)
                summary = scene.HtmlElement(scene.HtmlTag.SUMMARY, (scene.HtmlText(label),))
                rendered = (scene.HtmlElement(scene.HtmlTag.DETAILS, (summary, *render(part))),)
            else:
                rendered = render(part)
            context.work.consume(1 + len(texts) - start)
            scopes[part.offer.occurrence.identity] = ResourceCost({Axis.DISPLAY_TEXT: sum(map(len, texts[start:]))})
            return rendered

        def render(part: CandidateComposition[RenderTargetT, Realization]) -> tuple[scene.HtmlNode, ...]:
            context.work.consume()
            effects.extend(part.offer.effects)
            if part.offer.interaction:
                interactions.update(part.offer.occurrence.sources)

            def text(nodes: tuple[tree.Node, ...], *, in_link: bool = False) -> scene.HtmlNode:
                if not _inline_supported(nodes, context):
                    violations.append(
                        UnsupportedCapability(part.offer.occurrence.identity, "HTML block or entity text")
                    )
                    return scene.HtmlText("")
                result = html_text(nodes, in_link=in_link)
                texts.extend(_text_leaves(result))
                return result

            match part.offer.payload:
                case ControlRealization() as control:
                    if part.offer.form is not None:
                        rendered_form = HtmlFormRenderer(context.localization, context.chrome).render(
                            part.offer.form, disabled=control.disabled, style=control.style
                        )
                        texts.extend(_text_leaves(rendered_form))
                        return (rendered_form,)
                    action, route, url = _references(control.destination)
                    label = url.url if url is not None and not control.label.strip() else control.label
                    texts.append(label)
                    attributes = _attributes(
                        (scene.HtmlAttributeName.DISABLED, control.disabled or None),
                        (scene.HtmlAttributeName.ARIA_CURRENT, "page" if control.current else None),
                        (
                            scene.HtmlAttributeName.ARIA_PRESSED,
                            str(control.selected).lower() if control.selected is not None else None,
                        ),
                        (scene.HtmlAttributeName.TONE, control.style.value),
                    )
                    return (
                        scene.HtmlElement(
                            scene.HtmlTag.A if url is not None else scene.HtmlTag.BUTTON,
                            (scene.HtmlText(label),),
                            attributes=attributes,
                            action=action,
                            route=route,
                            url=url,
                        ),
                    )
                case EntityRealization() as entity:
                    picker = _picker(entity, context)
                    texts.extend(_text_leaves(picker))
                    return (picker,)
                case SelectRealization(navigation=navigation, summaries=summaries) as select:
                    overview = (
                        (
                            scene.HtmlElement(
                                scene.HtmlTag.UL,
                                tuple(
                                    scene.HtmlElement(scene.HtmlTag.LI, (text(summary.nodes),)) for summary in summaries
                                ),
                            ),
                        )
                        if summaries is not None
                        else ()
                    )
                    picker = _picker(select, context)
                    texts.extend(_text_leaves(picker))
                    result = (*overview, picker)
                    result += tuple(node for child in part.children for node in visit(child))
                    return (scene.HtmlElement(scene.HtmlTag.NAV, result),) if navigation else result
                case TextSequenceRealization() as sequence:
                    if sequence.list_ordered is not None:
                        items = tuple(
                            scene.HtmlElement(
                                scene.HtmlTag.LI,
                                (text(item.nodes),),
                                attributes=(scene.HtmlAttribute(scene.HtmlAttributeName.VALUE, item.ordinal),)
                                if sequence.list_ordered
                                else (),
                            )
                            for item in sequence.display_items
                        )
                        return (
                            scene.HtmlElement(scene.HtmlTag.OL if sequence.list_ordered else scene.HtmlTag.UL, items),
                            *(
                                (scene.HtmlElement(scene.HtmlTag.P, (text(sequence.notice),)),)
                                if sequence.notice
                                else ()
                            ),
                            *(node for child in part.children for node in visit(child)),
                        )
                    rendered = (
                        *tuple(
                            node
                            for index, item in enumerate(sequence.display_items)
                            for node in (
                                tree.literal((sequence.separator if index else sequence.prefix) + item.prefix),
                                *item.nodes,
                            )
                        ),
                        tree.literal(sequence.suffix),
                    )
                    return (
                        scene.HtmlElement(scene.HtmlTag.P, (text(rendered),)),
                        *(node for child in part.children for node in visit(child)),
                    )
                case StatusRealization() as status:
                    return (
                        scene.HtmlElement(
                            scene.HtmlTag.DIV,
                            (text(status.nodes),),
                            attributes=(
                                scene.HtmlAttribute(scene.HtmlAttributeName.ROLE, "status"),
                                scene.HtmlAttribute(scene.HtmlAttributeName.TONE, status.tone),
                                scene.HtmlAttribute(scene.HtmlAttributeName.EMPHASIS, status.emphasis),
                            ),
                            colour=scene.HtmlColourRef(status.colour) if status.colour is not None else None,
                        ),
                    )
                case ProgressRealization() as progress:
                    # Browsers hide the contents of a supported progress element.
                    label = f"{progress.label} " if progress.label else ""
                    caption = text((tree.literal(f"{label}{progress.value / progress.maximum:.0%} "),))
                    bar = scene.HtmlElement(
                        scene.HtmlTag.PROGRESS,
                        (text((tree.literal(f"{progress.value}/{progress.maximum}"),)),),
                        attributes=(
                            scene.HtmlAttribute(scene.HtmlAttributeName.VALUE, progress.value),
                            scene.HtmlAttribute(scene.HtmlAttributeName.MAX, progress.maximum),
                        ),
                    )
                    return (scene.HtmlElement(scene.HtmlTag.LABEL, (caption, bar)),)
                case MetricRealization() as metric:
                    return (
                        scene.HtmlElement(
                            scene.HtmlTag.DL,
                            (
                                scene.HtmlElement(scene.HtmlTag.DT, (text(metric.label),)),
                                scene.HtmlElement(scene.HtmlTag.DD, (text((tree.literal(metric.value),)),)),
                            ),
                            attributes=(scene.HtmlAttribute(scene.HtmlAttributeName.CLASS, "squid-metric"),),
                        ),
                    )
                case TimeRealization() as time:
                    prefix = (text(time.prefix),) if time.prefix else ()
                    content = scene.HtmlElement(
                        scene.HtmlTag.TIME,
                        (text((tree.literal(time.display),)),),
                        time=scene.HtmlTimeRef(time.instant.isoformat(), timezone=time.timezone, style=time.style),
                    )
                    return (scene.HtmlElement(scene.HtmlTag.P, (*prefix, content)),)
                case TextRealization() as payload:
                    if payload.shortening is not None and not payload.visible_nodes:
                        return ()
                    if payload.role == "code":
                        value = "".join(tree.plain(node) for node in payload.visible_nodes)
                        texts.append(value)
                        return (
                            scene.HtmlElement(
                                scene.HtmlTag.PRE, (scene.HtmlElement(scene.HtmlTag.CODE, (scene.HtmlText(value),)),)
                            ),
                        )
                    tag = (
                        scene.HtmlTag(f"h{payload.level}")
                        if payload.role == "heading"
                        else scene.HtmlTag.SMALL
                        if payload.role == "note"
                        else scene.HtmlTag.BLOCKQUOTE
                        if payload.role == "quote"
                        else scene.HtmlTag.P
                    )
                    return (scene.HtmlElement(tag, (text(payload.visible_nodes),)),)
                case TableRealization() as table:
                    context.work.consume(len(table.columns) + sum(1 + len(row.cells) for row in table.rows))
                    if table.form == TableForm.RECORDS:
                        return tuple(scene.HtmlElement(scene.HtmlTag.P, (text(nodes),)) for nodes in record_text(table))
                    heading = scene.HtmlElement(
                        scene.HtmlTag.TR,
                        tuple(scene.HtmlElement(scene.HtmlTag.TH, (text(column.nodes),)) for column in table.columns),
                    )
                    rows = tuple(
                        scene.HtmlElement(
                            scene.HtmlTag.TR,
                            tuple(scene.HtmlElement(scene.HtmlTag.TD, (text(cell.nodes),)) for cell in row.cells),
                        )
                        for row in table.rows
                    )
                    return (
                        scene.HtmlElement(
                            scene.HtmlTag.TABLE,
                            (
                                scene.HtmlElement(scene.HtmlTag.THEAD, (heading,)),
                                scene.HtmlElement(scene.HtmlTag.TBODY, rows),
                            ),
                        ),
                    )
                case DisclosureRealization(open=open_):
                    children = tuple(node for child in part.children for node in visit(child))
                    toggle = children[0]
                    if not isinstance(toggle, scene.HtmlElement) or toggle.action is None:
                        message = "disclosure needs its toggle control"
                        raise DrawInvariantError(message)
                    return (
                        scene.HtmlElement(
                            scene.HtmlTag.DETAILS,
                            (replace(toggle, tag=scene.HtmlTag.SUMMARY, action=None), *children[1:]),
                            attributes=(scene.HtmlAttribute(scene.HtmlAttributeName.OPEN, value=True),)
                            if open_
                            else (),
                            action=toggle.action,
                        ),
                    )
                case (ActionsRealization() | RowRealization()) as actions:
                    return (
                        scene.HtmlElement(
                            scene.HtmlTag.NAV,
                            tuple(node for child in part.children for node in visit(child)),
                            attributes=(
                                scene.HtmlAttribute(
                                    scene.HtmlAttributeName.CLASS,
                                    "squid-action-row" if isinstance(actions, RowRealization) else "squid-actions",
                                ),
                            ),
                        ),
                    )
                case FieldsRealization(notice=notice):
                    return (
                        *(node for child in part.children for node in visit(child)),
                        *((scene.HtmlElement(scene.HtmlTag.P, (text(notice),)),) if notice else ()),
                    )
                case FigureRealization(caption=caption):
                    media = tuple(
                        node for child in (part.children[:-1] if caption else part.children) for node in visit(child)
                    )
                    caption_nodes = (
                        (scene.HtmlElement(scene.HtmlTag.FIGCAPTION, visit(part.children[-1])),) if caption else ()
                    )
                    return (scene.HtmlElement(scene.HtmlTag.FIGURE, (*media, *caption_nodes)),)
                case DividerRealization():
                    return (scene.HtmlElement(scene.HtmlTag.HR),)
                case FlowRealization():
                    children = tuple(node for child in part.children for node in visit(child))
                    occurrence = part.offer.occurrence
                    value = occurrence.graph.units[occurrence.reference].value
                    if children and isinstance(value, Media) and value.display is MediaDisplay.COLLECTION:
                        gallery = scene.HtmlAttribute(scene.HtmlAttributeName.CLASS, "squid-gallery")
                        return (scene.HtmlElement(scene.HtmlTag.DIV, children, attributes=(gallery,)),)
                    return children
                case PanelRealization() as panel:
                    children = tuple(node for child in part.children for node in visit(child))
                    if panel.thumbnail is not None:
                        thumbnail = scene.HtmlElement(
                            scene.HtmlTag.IMG,
                            (),
                            attributes=(scene.HtmlAttribute(scene.HtmlAttributeName.ALT, panel.heading),),
                            url=scene.HtmlUrlRef(panel.thumbnail),
                        )
                        children = (*children[:1], thumbnail, *children[1:])
                    colour = scene.HtmlColourRef(panel.accent) if panel.accent is not None else None
                    tag = scene.HtmlTag.DIV if panel.kind == "block" else scene.HtmlTag(panel.kind)
                    attributes = _attributes(
                        (scene.HtmlAttributeName.CLASS, f"squid-{panel.kind}" if panel.framed else "squid-group"),
                        (scene.HtmlAttributeName.TONE, panel.tone),
                    )
                    return (scene.HtmlElement(tag, children, colour=colour, attributes=attributes),)
                case ImageRealization() as media:
                    asset = media.source if isinstance(media.source, Asset) else None
                    if asset is not None:
                        uses.append(SharedUse.attachment(asset))
                    return (
                        scene.HtmlElement(
                            scene.HtmlTag.IMG,
                            (),
                            attributes=(scene.HtmlAttribute(scene.HtmlAttributeName.ALT, media.description),),
                            url=scene.HtmlUrlRef(media.source) if isinstance(media.source, str) else None,
                            asset=scene.HtmlAssetRef(asset.key, asset.name, asset.media_type)
                            if asset is not None
                            else None,
                        ),
                    )
                case DownloadRealization() as download:
                    asset = download.asset
                    uses.append(SharedUse.attachment(asset))
                    visible = "".join(map(tree.plain, download.label)).strip()
                    label = download.label if visible else (tree.literal(asset.name),)
                    accessible = f"{visible} ({asset.name})" if visible and asset.name not in visible else None
                    link = scene.HtmlElement(
                        scene.HtmlTag.A,
                        (text(label, in_link=True),),
                        attributes=_attributes(
                            (scene.HtmlAttributeName.DOWNLOAD, asset.name),
                            (scene.HtmlAttributeName.ARIA_LABEL, accessible),
                            (scene.HtmlAttributeName.CLASS, "squid-download"),
                        ),
                        asset=scene.HtmlAssetRef(asset.key, asset.name, asset.media_type),
                    )
                    return (
                        (link, scene.HtmlElement(scene.HtmlTag.P, (text(download.description),)))
                        if download.description
                        else (link,)
                    )
                case unknown:
                    violations.append(UnsupportedCapability(part.offer.occurrence.identity, type(unknown).__name__))
                    return ()

        body = scene.HtmlBody(visit(candidate), locale=context.localization.locale)
        return Evaluation(
            additive_cost=scopes[candidate.offer.occurrence.identity],
            scoped_costs=scopes,
            resource_axes=frozenset({Axis.DISPLAY_TEXT}),
            resources=SharedResources.combine(uses),
            violations=tuple(violations),
            effects=tuple(effects),
            interactions=frozenset(interactions),
            preparation=body,
            text=tuple(texts),
        )

    def build(self, preparation: scene.HtmlBody, context: PlanningContext) -> scene.HtmlBody:
        context.work.consume()
        return preparation

    def validate(
        self, body: scene.HtmlBody, expected: Evaluation[Asset, scene.HtmlBody], context: PlanningContext
    ) -> None:
        texts: list[str] = []
        assets: set[ResourceIdentity] = {ResourceIdentity("attachment", asset.key) for asset in context.assets}

        def visit(node: scene.HtmlNode) -> None:
            context.work.consume()
            match node:
                case scene.HtmlText(content=content):
                    texts.append(content)
                case scene.HtmlElement():
                    if node.asset is not None:
                        identity = ResourceIdentity("attachment", node.asset.key)
                        use = expected.resources.uses.get(identity)
                        if use is None or (node.asset.name, node.asset.media_type) != (
                            use.value.name,
                            use.value.media_type,
                        ):
                            message = "HTML download disagrees with its declared asset"
                            raise DrawInvariantError(message)
                        assets.add(identity)
                    for child in node.children:
                        visit(child)

        for node in body.children:
            visit(node)
        if (
            body != expected.preparation
            or tuple(texts) != expected.text
            or assets != set(expected.resources.uses)
            or expected.cost != ResourceCost({Axis.DISPLAY_TEXT: sum(map(len, texts))})
        ):
            message = "built HTML composition disagrees with evaluation"
            raise DrawInvariantError(message)


def _references(
    destination: controls.Destination,
) -> tuple[scene.HtmlActionRef | None, scene.HtmlRouteRef | None, scene.HtmlUrlRef | None]:
    """The one scene reference an element carries for its destination."""
    match destination:
        case controls.Action(key, mode):
            return scene.HtmlActionRef(key, mode), None, None
        case controls.Route(route_id):
            return None, scene.HtmlRouteRef(route_id), None
        case controls.Url(url):
            return None, None, scene.HtmlUrlRef(url)


def _picker(realization: EntityRealization | SelectRealization, context: PlanningContext) -> scene.HtmlElement:
    """Render a choice or entity picker with its authored selection and limits."""
    attr = scene.HtmlAttributeName
    control = realization.node
    extra: tuple[scene.HtmlAttribute, ...] = ()
    if isinstance(realization, EntityRealization):
        entity = realization.node
        options = realization.choices
        name = entity.action
        action, route = scene.HtmlActionRef(name, entity.mode), None
        extra = _attributes(
            (attr.ENTITY_TYPE, entity.entity_type.value),
            (attr.CONVERSATION_TYPES, ",".join(value.value for value in entity.conversation_types)),
        )
        if not options:
            extra += _attributes(
                (attr.TYPE, "text"),
                (attr.VALUE, ",".join(value.encode() for value in entity.default_values)),
                (attr.PLACEHOLDER, entity.placeholder),
            )
    else:
        options = realization.node.options
        destination = realization.node.destination
        name = destination.key if isinstance(destination, controls.Action) else destination.route_id
        action, route, _ = _references(destination)

    children: list[scene.HtmlNode] = []
    disabled = control.disabled or control.max_values == 0
    selected = any(option.default for option in options)
    if options and control.max_values <= 1 and (not control.min_values or not selected):
        # Without a blank option the browser silently selects the first command.
        placeholder = control.placeholder or resolve_text(context.chrome.unanswered, context.localization).plain()
        children.append(_option("", placeholder, selected=not selected, disabled=control.min_values > 0))
    children.extend(
        _option(option.value, option.label, selected=option.default, description=option.description)
        for option in options
    )
    return scene.HtmlElement(
        scene.HtmlTag.SELECT if options else scene.HtmlTag.INPUT,
        tuple(children),
        attributes=_attributes(
            (attr.NAME, name),
            (attr.MULTIPLE, True if options and control.max_values > 1 else None),
            (attr.DISABLED, disabled or None),
            (attr.REQUIRED, True if control.min_values and not disabled else None),
            (attr.SELECTION_MIN, control.min_values),
            (attr.SELECTION_MAX, control.max_values),
            (attr.ARIA_LABEL, control.placeholder or name),
        )
        + extra,
        action=action,
        route=route,
        form=scene.HtmlFormRef(name, name) if action is not None else None,
    )
