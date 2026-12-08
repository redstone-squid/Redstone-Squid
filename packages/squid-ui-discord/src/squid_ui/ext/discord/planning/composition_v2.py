"""Direct Components V2 rules for the shared composition boundary."""

from dataclasses import dataclass, replace
from datetime import datetime

from squid_i18n import tree
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import FidelityEffect, SemanticRef
from squid_ui.content.assets import Asset
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.content.text import Markup, Text, TextLike, resolve_text
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.capabilities import DiscordCapability
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.composition_discord import (
    button_violations,
    constrain_offers,
    discord_text,
    discord_time_prefix,
    escape_text,
    resolve_button,
    resolve_select,
    select_violations,
)
from squid_ui.ext.discord.planning.native_extensions import NativeComposition, NativePlacement
from squid_ui.ext.discord.planning.native_offers import gallery_offers
from squid_ui.ext.discord.planning.policy import DiscordOfferPolicy
from squid_ui.ext.discord.planning.realizations import (
    CardRealization,
    ClassicContentRealization,
    FileRealization,
    GalleryRealization,
    NativeSectionRealization,
    OpaqueRealization,
    PremiumRealization,
    SeparatorRealization,
    ThumbnailRealization,
)
from squid_ui.ext.discord.primitives import nodes as primitive
from squid_ui.interactions.ownership import Uncontrolled
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    CandidateComposition,
    CandidateViolation,
    CapacityExceeded,
    ConstraintViolation,
    DiscoveryCompletion,
    Evaluation,
    LocalCapacityExceeded,
    OccurrenceId,
    OfferDiscovery,
    PlanningContext,
    RealizationOffer,
    ResourceIdentity,
    SemanticOccurrence,
    SharedResources,
    SharedUse,
    UnsupportedCapability,
)
from squid_ui.planning.offers import semantic_offers
from squid_ui.planning.offers.content import paragraph_offers
from squid_ui.planning.offers.interactions import action_binding, action_display
from squid_ui.planning.offers.navigation import control_key
from squid_ui.planning.offers.policy import OfferScope
from squid_ui.planning.realizations import (
    ActionsRealization,
    ClusterRealization,
    ControlRealization,
    DividerRealization,
    DownloadRealization,
    EntityRealization,
    FieldsRealization,
    FigureRealization,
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
    matrix_text,
    record_text,
)
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.semantic_index import StructuralGroup
from squid_ui.target_types import Axis, Capability

_COMPONENT_COSTS = (EMPTY_COST, *(ResourceCost({Axis.COMPONENTS: count}) for count in range(1, 4)))


@dataclass(frozen=True, slots=True)
class _PreparedSection(ClusterRealization):
    """The callback-free display and text cost of a keyed paragraph and button."""

    section: scene.Section
    label: TextRealization
    control: ControlRealization
    text_cost: ResourceCost

    @classmethod
    def discover(
        cls,
        scope: OfferScope,
        paragraph_node: sem.Paragraph,
        action_node: sem.Action,
        button_id: OccurrenceId,
        key: str,
        limits: V2Limits,
        previous: _PreparedSection | None,
    ) -> _PreparedSection | None:
        paragraph = OfferDiscovery.of(paragraph_offers(scope, paragraph_node))
        if len(paragraph.offers) != 1 or paragraph.completion != DiscoveryCompletion.COMPLETE:
            return None
        (text_offer,) = paragraph.offers
        label = text_offer.payload
        if text_offer.fragments or text_offer.effects or text_offer.rejections or type(label) is not TextRealization:
            return None
        control = action_display(key, action_node, resolve_text(action_node.label, scope.context.localization).plain())
        if (
            limits.section_texts < 1
            or button_violations(control, limits.components, button_id)
            or not (content := discord_text(label, scope.context.escape_text))
        ):
            return None
        if (
            previous is not None
            and previous.section.texts[0].content == content
            and previous.label == label
            and previous.control == control
        ):
            return previous
        section = scene.Section((scene.Text(content, Markup.DISCORD_MARKDOWN),), resolve_button(control))
        return cls(section, label, control, ResourceCost({Axis.COMPONENTS: 1, Axis.DISPLAY_TEXT: len(content)}))


@dataclass(frozen=True, slots=True)
class _CachedSection:
    prepared: _PreparedSection
    content: TextLike | None
    caption: TextLike | None
    environment: tuple[object, ...]

    @staticmethod
    def source(value: TextLike) -> TextLike | None:
        if type(value) is str or (type(value) is Text and value.has_comparable_bindings()):
            return value
        return None

    def matches(self, content: TextLike, caption: TextLike, environment: tuple[object, ...]) -> bool:
        return (
            self.content is not None
            and self.caption is not None
            and self.environment == environment
            and (self.content is content or self.content == self.source(content))
            and (self.caption is caption or self.caption == self.source(caption))
        )


@dataclass(frozen=True, slots=True)
class V2CompositionRules[RenderTargetT]:
    limits: V2Limits = V2Limits()

    @property
    def policy(self) -> DiscordOfferPolicy:
        return DiscordOfferPolicy(
            table_forms=(TableForm.RECORDS, TableForm.MATRIX),
            panels=True,
            nested_panels=False,
            character_budgets=True,
            native_controls=True,
            native_v2=True,
            row_controls=self.limits.components.row_buttons,
            select_options_per_page=self.limits.components.select_options or None,
        )

    def independent_page_parts(
        self, root: CandidateComposition[RenderTargetT, Realization], context: PlanningContext
    ) -> tuple[CandidateComposition[RenderTargetT, Realization], ...] | None:
        """Split a flow root into top-level text and uncontrolled pagers.

        Transparent groups around them flatten away. Each part's V2 components and
        characters then add up, so the joined message needs no further checks.
        """
        if (
            context.assets
            or context.capacities != self.limits.capacities
            or type(root.offer.payload) is not FlowRealization
        ):
            return None

        parts: list[CandidateComposition[RenderTargetT, Realization]] = []
        pending = [(child, True) for child in reversed(root.children)]
        while pending:
            context.work.consume()
            part, top_level = pending.pop()
            offer = part.offer
            value = offer.occurrence.graph.units[offer.occurrence.reference].value
            if offer.effects or offer.atomic is not None or offer.binding is not None or offer.form is not None:
                return None
            if offer.region is not None:
                if (
                    not top_level
                    or type(value) is not sem.Paginated
                    or not isinstance(offer.region.owner, Uncontrolled)
                ):
                    return None
            elif not isinstance(
                value, sem.Group | sem.Stack | StructuralGroup | sem.Paragraph | sem.Heading | sem.Note
            ):
                return None
            if type(offer.payload) not in (FlowRealization, TextRealization):
                return None
            standalone = offer.region is not None or isinstance(offer.payload, TextRealization)
            if top_level and standalone:
                parts.append(part)
            pending.extend((child, top_level and not standalone) for child in reversed(part.children))

        return tuple(parts)

    def join_independent_pages(self, parts: tuple[scene.ComponentsV2, ...]) -> scene.ComponentsV2:
        return scene.ComponentsV2(tuple(node for part in parts for node in part.children))

    def offers(
        self, occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext
    ) -> OfferDiscovery[RenderTargetT, Realization]:
        value = occurrence.graph.units[occurrence.reference].value
        if isinstance(value, sem.Cluster) and value.key is not None and occurrence.fragment is None:
            fixed = self._action_section(occurrence, context)
            if fixed is not None:
                return fixed
        return self._ordinary_offers(occurrence, context)

    def _action_section(
        self,
        occurrence: SemanticOccurrence[RenderTargetT],
        context: PlanningContext,
    ) -> OfferDiscovery[RenderTargetT, Realization] | None:
        """Prepare the fixed containers together, retaining the ordinary text and action domains."""

        def children(parent: SemanticOccurrence[RenderTargetT]) -> tuple[SemanticOccurrence[RenderTargetT], ...]:
            refs = parent.graph.children[parent.reference]
            context.work.consume(len(refs))
            return tuple(
                replace(
                    parent,
                    reference=ref,
                    identity=OccurrenceId((*parent.identity.path, ref.keys[-1])),
                    palette=context.palette,
                )
                for ref in refs
            )

        graph = occurrence.graph
        match graph.children.get(occurrence.reference, ()):
            case (text_ref, row_ref):
                paragraph_node = graph.units[text_ref].value
                row_node = graph.units[row_ref].value
            case _:
                return None
        if not isinstance(paragraph_node, sem.Paragraph) or not isinstance(row_node, sem.ActionRow):
            return None
        match row_node.controls:
            case (sem.Action() as action_node,):
                pass
            case _:
                return None
        text, row = children(occurrence)
        (button,) = children(row)
        scope = OfferScope(text, context, self.policy)
        if scope.keep is not None and scope.text_capacity is not None:
            return None
        key = control_key(button, consume=context.work.consume)
        cache = context.prepared_fragments
        path = occurrence.reference.keys
        entry = cache.get(_CachedSection, path) if cache is not None else None
        environment = (
            context.localization,
            scope.text_capacity,
            self.limits,
            context.escape_text is escape_text,
            key,
            action_node.mode,
            controls.button_style(action_node.tone, action_node.emphasis),
            action_node.available,
        )
        standard_escape = context.escape_text is None or context.escape_text is escape_text
        if (
            entry is not None
            and standard_escape
            and entry.matches(paragraph_node.content, action_node.label, environment)
        ):
            prepared = entry.prepared
        else:
            prepared = _PreparedSection.discover(
                scope, paragraph_node, action_node, button.identity, key, self.limits, entry.prepared if entry else None
            )
            if prepared is None:
                return None
            if cache is not None:
                cache.put(
                    path,
                    _CachedSection(
                        prepared,
                        _CachedSection.source(paragraph_node.content) if standard_escape else None,
                        _CachedSection.source(action_node.label) if standard_escape else None,
                        environment,
                    ),
                )

        text_choice = RealizationOffer[RenderTargetT, Realization](
            text, "text", prepared.label, minimum_cost=_COMPONENT_COSTS[1]
        )
        button_choice = RealizationOffer[RenderTargetT, Realization](
            button,
            "button",
            prepared.control,
            interaction=True,
            binding=action_binding(key, action_node),
            minimum_cost=_COMPONENT_COSTS[1],
        )
        row_offer = RealizationOffer[RenderTargetT, Realization](
            row, "container", RowRealization(), (button,), minimum_cost=_COMPONENT_COSTS[1]
        )
        cluster = RealizationOffer[RenderTargetT, Realization](
            occurrence, "container", prepared, (text, row), flow=True, minimum_cost=EMPTY_COST
        )
        return OfferDiscovery(
            (cluster,),
            fixed_descendants=(text_choice, row_offer, button_choice),
        )

    def _ordinary_offers(
        self, occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext
    ) -> OfferDiscovery[RenderTargetT, Realization]:
        value = occurrence.graph.units[occurrence.reference].value
        if isinstance(value, primitive.Section) and not 1 <= len(value.texts) <= self.limits.section_texts:
            context.work.consume()
            return OfferDiscovery(())
        offers = (
            gallery_offers(occurrence, context, value)
            if (isinstance(value, sem.Media) and value.display is sem.MediaDisplay.COLLECTION and value.items)
            else semantic_offers(
                occurrence,
                context,
                self.policy,
            )
        )

        checked = OfferDiscovery.of(constrain_offers(offers, context, self.limits.components, v2=self.limits))
        return replace(checked, offers=tuple(self._bound_offer(offer, context) for offer in checked.offers))

    def _bound_offer(
        self, offer: RealizationOffer[RenderTargetT, Realization], context: PlanningContext
    ) -> RealizationOffer[RenderTargetT, Realization]:
        match offer.payload:
            case NativeSectionRealization():
                accessory = offer.children[-1]
                # A valid section must realize at least one text component.
                # An opaque accessory can declare its own component cost.
                known_accessory = isinstance(
                    accessory.graph.units[accessory.reference].value,
                    primitive.Button
                    | primitive.RoutedButton
                    | primitive.LinkButton
                    | primitive.PremiumButton
                    | primitive.Thumbnail,
                )
                return replace(
                    offer, minimum_cost=_COMPONENT_COSTS[1], minimum_subtree_cost=_COMPONENT_COSTS[2 + known_accessory]
                )
            case RowRealization() | ControlRealization() | PremiumRealization():
                count = 1
            case (
                ThumbnailRealization()
                | DividerRealization()
                | SeparatorRealization()
                | FileRealization()
                | ImageRealization()
                | DownloadRealization()
            ):
                count = 1
            case SelectRealization() | EntityRealization():
                count = 2
            case PanelRealization(framed=framed, thumbnail=thumbnail):
                count = int(framed) + (2 if thumbnail is not None else 0)
            case ActionsRealization():
                # Direct controls require a row. Count the row once even when
                # several controls can share it.
                count = int(
                    any(
                        isinstance(
                            child.graph.units[child.reference].value,
                            sem.Action
                            | sem.RoutedAction
                            | sem.Link
                            | sem.Toggle
                            | sem.FormTrigger
                            | primitive.Button
                            | primitive.RoutedButton
                            | primitive.LinkButton
                            | primitive.PremiumButton,
                        )
                        for child in offer.children
                    )
                )
            case TextRealization() as payload:
                count = int(bool(discord_text(payload, context.escape_text)))
            case FlowRealization() | TextSequenceRealization():
                count = 0
            case _:
                return offer
        return replace(offer, minimum_cost=_COMPONENT_COSTS[count])

    def evaluate(
        self, candidate: CandidateComposition[RenderTargetT, Realization], context: PlanningContext
    ) -> Evaluation[object, scene.ComponentsV2]:
        texts: list[str] = []
        text_chars = 0
        scopes: dict[OccurrenceId, ResourceCost] = {}
        scoped_resources: dict[OccurrenceId, frozenset[ResourceIdentity]] = {}
        uses: list[SharedUse[object]] = [
            SharedUse(
                ResourceIdentity("attachment", asset.key),
                asset,
                ResourceCost({Axis.ATTACHMENTS: int(asset.url is None)}),
            )
            for asset in context.assets
        ]
        violations: list[CandidateViolation] = []
        effects: list[FidelityEffect] = []
        interactions: set[SemanticRef] = set()
        components = 0
        native_contracts: dict[str, NativeComposition] = {}

        def text(nodes: tuple[tree.Node, ...]) -> tuple[scene.Node, ...]:
            nonlocal components, text_chars
            return rendered_text(tree.markdown(nodes, discord=True, escape=context.escape_text))

        def rendered_text(rendered: str) -> tuple[scene.Node, ...]:
            nonlocal components, text_chars
            text_chars += len(rendered)
            if rendered:
                components += 1
                texts.append(rendered)
                return (scene.Text(rendered, Markup.DISCORD_MARKDOWN),)
            return ()

        def realize(
            part: CandidateComposition[RenderTargetT, Realization],
            *,
            in_panel: bool,
            in_row: bool = False,
            in_accessory: bool = False,
        ) -> tuple[scene.Node, ...]:
            nonlocal components, text_chars
            context.work.consume()
            effects.extend(part.offer.effects)
            if part.offer.interaction:
                interactions.update(part.offer.occurrence.sources)
            match part.offer.payload:
                case OpaqueRealization(node=node, resource=resource, composition=native):
                    slot: NativePlacement = (
                        "accessory" if in_accessory else "row" if in_row else "panel" if in_panel else "root"
                    )
                    if slot not in native.placements:
                        violations.append(
                            ConstraintViolation(part.offer.occurrence.identity, f"native extension placement: {slot}")
                        )
                    components += native.contract.cost.get(Axis.COMPONENTS)
                    text_chars += native.contract.cost.get(Axis.DISPLAY_TEXT)
                    texts.extend(native.text)
                    uses.extend(SharedUse[object](use.identity, use.value, use.cost) for use in native.resources)
                    uses.append(resource)
                    native_contracts[resource.identity.key] = native
                    return (node,)
                case NativeSectionRealization():
                    identity = part.offer.occurrence.identity
                    components += 1
                    children = tuple(node for child in part.children[:-1] for node in visit(child, in_panel=in_panel))
                    accessories = visit(part.children[-1], in_panel=in_panel, in_row=True, in_accessory=True)
                    if (
                        not 1 <= len(children) <= self.limits.section_texts
                        or len(part.children) - 1 > self.limits.section_texts
                        or any(not isinstance(node, scene.Text) for node in children)
                    ):
                        violations.append(ConstraintViolation(identity, "section text slots exceed native limits"))
                    if len(accessories) != 1 or not isinstance(
                        accessories[0],
                        scene.Thumbnail
                        | scene.Button
                        | scene.RoutedButton
                        | scene.Link
                        | scene.PremiumButton
                        | scene.Extension,
                    ):
                        violations.append(ConstraintViolation(identity, "section needs one accessory"))
                        return ()
                    return (
                        scene.Section(tuple(node for node in children if isinstance(node, scene.Text)), accessories[0]),
                    )
                case ThumbnailRealization(node=node):
                    components += 1
                    if not in_row:
                        violations.append(
                            ConstraintViolation(part.offer.occurrence.identity, "thumbnail needs a section")
                        )
                    if len(node.description or "") > self.limits.gallery_item_description:
                        violations.append(
                            LocalCapacityExceeded(
                                part.offer.occurrence.identity,
                                "thumbnail.description",
                                len(node.description or ""),
                                self.limits.gallery_item_description,
                            )
                        )
                    return (node,)
                case SeparatorRealization(node=node):
                    components += 1
                    return (node,)
                case PremiumRealization(sku_id=sku_id):
                    identity = part.offer.occurrence.identity
                    if DiscordCapability.ACTIONS_PREMIUM not in context.capabilities:
                        violations.append(UnsupportedCapability(identity, "Discord premium buttons"))
                    if self.limits.components.row_buttons < 1:
                        violations.append(LocalCapacityExceeded(identity, "row.buttons", 1, 0))
                    components += 1 if in_row else 2
                    premium = scene.PremiumButton(sku_id=sku_id)
                    return (premium,) if in_row else (scene.Row((premium,)),)
                case ControlRealization() as control:
                    identity = part.offer.occurrence.identity
                    violations.extend(button_violations(control, self.limits.components, identity))
                    components += 1 if in_row else 2
                    button = resolve_button(control)
                    return (button,) if in_row else (scene.Row((button,)),)
                case ActionsRealization():
                    output: list[scene.Node] = []
                    pending: list[
                        scene.Button | scene.RoutedButton | scene.Link | scene.PremiumButton | scene.Extension
                    ] = []
                    size = self.limits.components.row_buttons

                    def flush() -> None:
                        nonlocal components
                        if pending:
                            output.append(scene.Row(tuple(pending)))
                            pending.clear()
                            components += 1

                    for child in part.children:
                        if isinstance(child.offer.payload, ActionsRealization):
                            flush()
                        for item in visit(child, in_panel=in_panel, in_row=True):
                            if isinstance(
                                item,
                                scene.Button | scene.RoutedButton | scene.Link | scene.PremiumButton | scene.Extension,
                            ):
                                pending.append(item)
                                if len(pending) == size:
                                    flush()
                            else:
                                flush()
                                output.append(item)
                    flush()
                    return tuple(output)
                case RowRealization():
                    components += int(not in_accessory)
                    if not part.children:
                        violations.append(ConstraintViolation(part.offer.occurrence.identity, "row needs a button"))
                    if len(part.children) > self.limits.components.row_buttons:
                        violations.append(
                            LocalCapacityExceeded(
                                part.offer.occurrence.identity,
                                "row.buttons",
                                len(part.children),
                                self.limits.components.row_buttons,
                            )
                        )
                    items: list[
                        scene.Button | scene.RoutedButton | scene.Link | scene.PremiumButton | scene.Extension
                    ] = []
                    for child in part.children:
                        for item in visit(child, in_panel=in_panel, in_row=True):
                            if not isinstance(
                                item,
                                scene.Button | scene.RoutedButton | scene.Link | scene.PremiumButton | scene.Extension,
                            ):
                                message = "navigation row contains a non-button"
                                raise DrawInvariantError(message)
                            items.append(item)
                    return tuple(items) if in_accessory else (scene.Row(tuple(items)),)
                case EntityRealization(node=node):
                    resolved = resolve_select(node)
                    if Capability.ACTIONS_ENTITY not in context.capabilities:
                        violations.append(
                            UnsupportedCapability(part.offer.occurrence.identity, "native entity discovery")
                        )
                    violations.extend(
                        select_violations(resolved, self.limits.components, part.offer.occurrence.identity)
                    )
                    components += 2
                    return (resolved,)
                case SelectRealization(node=node, summaries=summaries):
                    resolved = resolve_select(node)
                    overview = (
                        rendered_text(
                            "\n".join(
                                tree.markdown(item.nodes, discord=True, escape=context.escape_text)
                                for item in summaries
                            )
                        )
                        if summaries is not None
                        else ()
                    )
                    components += 2
                    violations.extend(
                        select_violations(resolved, self.limits.components, part.offer.occurrence.identity)
                    )
                    return (
                        *overview,
                        resolved,
                        *(resolved for child in part.children for resolved in visit(child, in_panel=in_panel)),
                    )
                case TextSequenceRealization() as sequence:
                    rendered = (
                        sequence.prefix
                        + "".join(
                            (sequence.separator if index and not item.continuation else "")
                            + item.prefix
                            + (
                                "".join(tree.plain(node) for node in item.nodes)
                                if sequence.literal
                                else tree.markdown(item.nodes, discord=True, escape=context.escape_text)
                            )
                            for index, item in enumerate(sequence.display_items)
                        )
                        + sequence.suffix
                    )
                    if sequence.notice:
                        rendered += ("\n" if rendered else "") + tree.markdown(
                            sequence.notice, discord=True, escape=context.escape_text
                        )
                    return (
                        *rendered_text(rendered),
                        *(node for child in part.children for node in visit(child, in_panel=in_panel)),
                    )
                case TimeRealization() as time:
                    rendered_text(discord_text(time, context.escape_text))
                    prefix = discord_time_prefix(time, context.escape_text) or None
                    return (
                        scene.Time(instant=time.instant, style=time.style or "f", prefix=prefix)
                        if time.timezone is None
                        else scene.ZonedTime(instant=time.instant, timezone=time.timezone, prefix=prefix),
                    )
                case TextRealization() as payload:
                    return rendered_text(discord_text(payload, context.escape_text))
                case TableRealization() as table:
                    context.work.consume(len(table.columns) + sum(1 + len(row.cells) for row in table.rows))
                    if table.form == TableForm.MATRIX:
                        return rendered_text(matrix_text(table))
                    if table.form != TableForm.RECORDS:
                        violations.append(UnsupportedCapability(part.offer.occurrence.identity, "native table"))
                    return tuple(node for row in record_text(table) for node in text(row))
                case FileRealization(node=node):
                    identity = part.offer.occurrence.identity
                    matches = [asset for asset in context.assets if asset.key == node.asset_key]
                    if len(matches) != 1 or (node.name, node.media_type) != (matches[0].name, matches[0].media_type):
                        violations.append(ConstraintViolation(identity, "file must match one declared asset"))
                    else:
                        uses.append(
                            SharedUse(
                                ResourceIdentity("attachment", node.asset_key),
                                matches[0],
                                ResourceCost({Axis.ATTACHMENTS: 1}),
                            )
                        )
                    components += 1
                    return (node,)
                case GalleryRealization(items=gallery_items, collection=collection, assets=gallery_assets):
                    identity = part.offer.occurrence.identity
                    if (not gallery_items and not collection) or self.limits.gallery_items < 1:
                        violations.append(ConstraintViolation(identity, "gallery needs an item and positive capacity"))
                    if not collection and len(gallery_items) > self.limits.gallery_items:
                        violations.append(
                            LocalCapacityExceeded(
                                identity, "gallery.items", len(gallery_items), self.limits.gallery_items
                            )
                        )
                    for index, gallery_item in enumerate(gallery_items):
                        context.work.consume()
                        if len(gallery_item.description or "") > self.limits.gallery_item_description:
                            violations.append(
                                LocalCapacityExceeded(
                                    identity,
                                    "gallery.description",
                                    len(gallery_item.description or ""),
                                    self.limits.gallery_item_description,
                                )
                            )
                        if gallery_item.asset_name is not None:
                            source = gallery_assets[index] if gallery_assets else None
                            matches = (
                                [source]
                                if source is not None
                                else [asset for asset in context.assets if asset.name == gallery_item.asset_name]
                            )
                            if len(matches) != 1 or gallery_item.url != f"attachment://{gallery_item.asset_name}":
                                violations.append(
                                    ConstraintViolation(identity, "gallery image must match one declared attachment")
                                )
                            else:
                                uses.append(
                                    SharedUse(
                                        ResourceIdentity("attachment", matches[0].key),
                                        matches[0],
                                        ResourceCost({Axis.ATTACHMENTS: 1}),
                                    )
                                )
                        elif gallery_item.url.startswith("attachment://"):
                            violations.append(ConstraintViolation(identity, "gallery attachment needs its asset name"))
                    size = max(1, self.limits.gallery_items) if collection else max(1, len(gallery_items))
                    galleries = tuple(
                        scene.Gallery(gallery_items[start : start + size])
                        for start in range(0, len(gallery_items), size)
                    )
                    components += len(galleries)
                    return galleries
                case ImageRealization() as media:
                    components += 1
                    if len(media.description) > self.limits.gallery_item_description:
                        violations.append(
                            LocalCapacityExceeded(
                                part.offer.occurrence.identity,
                                "image.description",
                                len(media.description),
                                self.limits.gallery_item_description,
                            )
                        )
                    if not in_accessory and self.limits.gallery_items < 1:
                        violations.append(
                            LocalCapacityExceeded(
                                part.offer.occurrence.identity, "gallery.items", 1, self.limits.gallery_items
                            )
                        )
                    asset = media.source if isinstance(media.source, Asset) else None
                    if asset is not None:
                        uses.append(
                            SharedUse(
                                ResourceIdentity("attachment", asset.key),
                                asset,
                                ResourceCost({Axis.ATTACHMENTS: int(asset.url is None)}),
                            )
                        )
                    url = (asset.url or f"attachment://{asset.name}") if asset is not None else str(media.source)
                    if in_accessory:
                        return (scene.Thumbnail(url, media.description or None, media.spoiler),)
                    return (
                        scene.Gallery(
                            (
                                scene.GalleryItem(
                                    url,
                                    media.description or None,
                                    media.spoiler,
                                    asset.name if asset is not None else None,
                                ),
                            )
                        ),
                    )
                case DownloadRealization() as download:
                    components += 1
                    uses.append(
                        SharedUse(
                            ResourceIdentity("attachment", download.asset.key),
                            download.asset,
                            ResourceCost({Axis.ATTACHMENTS: int(download.asset.url is None)}),
                        )
                    )
                    label = download.label
                    caption = label + ((tree.literal("\n"), *download.description) if download.description else ())
                    return (
                        *text(caption),
                        scene.File(
                            asset_key=download.asset.key,
                            name=download.asset.name,
                            media_type=download.asset.media_type,
                            spoiler=download.spoiler,
                        ),
                    )
                case PanelRealization() as panel:
                    components += int(panel.framed)
                    if in_panel and panel.framed:
                        violations.append(ConstraintViolation(part.offer.occurrence.identity, "nested V2 container"))
                    children = tuple(
                        node for child in part.children for node in visit(child, in_panel=in_panel or panel.framed)
                    )
                    if panel.thumbnail is not None:
                        if not children or not isinstance(children[0], scene.Text):
                            violations.append(
                                ConstraintViolation(part.offer.occurrence.identity, "thumbnail needs a heading")
                            )
                        else:
                            components += 2
                            if self.limits.section_texts < 1:
                                violations.append(
                                    LocalCapacityExceeded(
                                        part.offer.occurrence.identity, "section.texts", 1, self.limits.section_texts
                                    )
                                )
                            children = (scene.Section((children[0],), scene.Thumbnail(panel.thumbnail)), *children[1:])
                    return (scene.Panel(children, panel.accent, panel.spoiler),) if panel.framed else children
                case FieldsRealization(notice=notice):
                    return (
                        *(node for child in part.children for node in visit(child, in_panel=in_panel)),
                        *text(notice),
                    )
                case _PreparedSection() as prepared if len(part.children) == 2:
                    label, row = part.children
                    # A partition can select a fragment of the originally prepared subtree.
                    if (
                        label.offer.payload == prepared.label
                        and isinstance(row.offer.payload, RowRealization)
                        and len(row.children) == 1
                        and (button := row.children[0]).offer.payload == prepared.control
                    ):
                        content = prepared.section.texts[0].content
                        context.work.consume(3)
                        components += 3
                        text_chars += len(content)
                        texts.append(content)
                        interactions.update(button.offer.occurrence.sources)
                        if context.measure_scopes:
                            for child, cost in (
                                (label, prepared.text_cost),
                                (row, _COMPONENT_COSTS[1]),
                                (button, _COMPONENT_COSTS[1]),
                            ):
                                scopes[child.offer.occurrence.identity] = cost
                                scoped_resources[child.offer.occurrence.identity] = frozenset()
                        return (prepared.section,)
                    return cluster_nodes(part, in_panel)
                case ClusterRealization() if len(part.children) > 1:
                    return cluster_nodes(part, in_panel)
                case FigureRealization() if in_accessory:
                    return tuple(
                        node for child in part.children for node in visit(child, in_panel=in_panel, in_accessory=True)
                    )
                case DividerRealization():
                    components += 1
                    return (scene.Separator(),)
                case FlowRealization():
                    return tuple(node for child in part.children for node in visit(child, in_panel=in_panel))
                case CardRealization() | ClassicContentRealization():
                    violations.append(
                        UnsupportedCapability(part.offer.occurrence.identity, "classic message structure")
                    )
                    return ()
                case unknown:  # pyright: ignore[reportUnnecessaryComparison]  # Exhaustiveness check.
                    violations.append(
                        UnsupportedCapability(
                            part.offer.occurrence.identity, f"native realization {type(unknown).__name__}"
                        )
                    )
                    return ()

        def cluster_nodes(
            part: CandidateComposition[RenderTargetT, Realization], in_panel: bool
        ) -> tuple[scene.Node, ...]:
            nonlocal components
            *body, tail = part.children
            children = tuple(node for child in body for node in visit(child, in_panel=in_panel))
            section_texts = tuple(node for node in children if isinstance(node, scene.Text))
            if len(section_texts) != len(children) or not 1 <= len(children) <= self.limits.section_texts:
                return (*children, *visit(tail, in_panel=in_panel))
            match tail.offer.payload, tail.children:
                case (RowRealization(), (button,)) if isinstance(button.offer.payload, ControlRealization):
                    pass
                case (FigureRealization(caption=False), (image,)) if (
                    isinstance(image.offer.payload, ImageRealization)
                    and isinstance(image.offer.payload.source, str)
                    and not image.offer.payload.source.startswith("attachment://")
                ):
                    pass
                case _:
                    return (*children, *visit(tail, in_panel=in_panel))
            (accessory,) = visit(tail, in_panel=in_panel, in_accessory=True)
            assert isinstance(accessory, scene.Button | scene.RoutedButton | scene.Link | scene.Thumbnail)
            components += 1
            return (scene.Section(section_texts, accessory),)

        def visit(
            part: CandidateComposition[RenderTargetT, Realization],
            *,
            in_panel: bool,
            in_row: bool = False,
            in_accessory: bool = False,
        ) -> tuple[scene.Node, ...]:
            if not context.measure_scopes:
                return realize(part, in_panel=in_panel, in_row=in_row, in_accessory=in_accessory)
            components_before, text_before, uses_before = components, text_chars, len(uses)
            nodes = realize(part, in_panel=in_panel, in_row=in_row, in_accessory=in_accessory)
            # An asset used by a sibling still counts within this subtree's budget.
            shared = SharedResources.combine(uses[uses_before:])
            scoped_resources[part.offer.occurrence.identity] = frozenset(shared.uses)
            scopes[part.offer.occurrence.identity] = (
                ResourceCost(
                    {Axis.COMPONENTS: components - components_before, Axis.DISPLAY_TEXT: text_chars - text_before}
                )
                + shared.cost
            )
            return nodes

        preparation = scene.ComponentsV2(visit(candidate, in_panel=False))
        resources = SharedResources.combine(uses)
        additive = ResourceCost({Axis.COMPONENTS: components, Axis.DISPLAY_TEXT: sum(map(len, texts))})
        violations.extend(
            CapacityExceeded(candidate.offer.occurrence.identity, axis, used, capacity)
            for axis, used, capacity in (additive + resources.cost).over(self.limits.capacities)
        )
        return Evaluation(
            additive,
            resources,
            tuple(violations),
            tuple(effects),
            interactions=frozenset(interactions),
            preparation=preparation,
            text=tuple(texts),
            resource_axes=frozenset({Axis.COMPONENTS, Axis.DISPLAY_TEXT, Axis.ATTACHMENTS}),
            scoped_costs=scopes,
            scoped_resources=scoped_resources,
            validation=native_contracts,
        )

    def build(self, preparation: scene.ComponentsV2, context: PlanningContext) -> scene.ComponentsV2:
        context.work.consume()
        return preparation

    def validate(
        self, body: scene.ComponentsV2, expected: Evaluation[object, scene.ComponentsV2], context: PlanningContext
    ) -> None:
        texts: list[str] = []
        assets: set[str] = {asset.key for asset in context.assets}
        components = 0

        def visit(node: scene.Node, *, in_panel: bool, slot: NativePlacement = "root") -> None:
            nonlocal components
            context.work.consume()
            components += 1
            match node:
                case scene.Extension():
                    key = node.payload.get("resource")
                    native = expected.validation.get(key) if isinstance(key, str) else None
                    resource = (
                        expected.resources.uses.get(ResourceIdentity("native", key)) if isinstance(key, str) else None
                    )
                    if not isinstance(native, NativeComposition) or resource is None or slot not in native.placements:
                        message = "built extension lacks a valid composition placement or resource"
                        raise DrawInvariantError(message)
                    if native.measure(node, resource.value, context) != native.contract.cost:
                        message = "built extension disagrees with independent measurement"
                        raise DrawInvariantError(message)
                    components += native.contract.cost.get(Axis.COMPONENTS) - 1
                    texts.extend(native.text)
                    assets.update(use.value.key for use in native.resources)
                case scene.Row(items=items):
                    if len(items) > self.limits.components.row_buttons:
                        msg = "built V2 action row exceeds its limit"
                        raise DrawInvariantError(msg)
                    for item in items:
                        visit(item, in_panel=in_panel, slot="row")
                case scene.Button() | scene.RoutedButton() | scene.Link():
                    if (not node.label and node.emoji is None) or len(
                        node.label or ""
                    ) > self.limits.components.button_label:
                        msg = "built V2 button violates its label limit"
                        raise DrawInvariantError(msg)
                    if (
                        isinstance(node, scene.RoutedButton) and len(node.route_id) > self.limits.components.custom_id
                    ) or (isinstance(node, scene.Link) and len(node.url) > self.limits.components.link_url):
                        msg = "built V2 button violates its destination limit"
                        raise DrawInvariantError(msg)
                case scene.Select() | scene.RoutedSelect() | scene.EntitySelect():
                    components += 1  # Selects occupy an implicit action row.
                    if select_violations(node, self.limits.components, OccurrenceId(("root",))):
                        msg_0 = "built V2 select violates its limits"
                        raise DrawInvariantError(msg_0)
                case scene.Text(content=content):
                    texts.append(content)
                case scene.Time():
                    instant = datetime.fromisoformat(node.instant)
                    texts.append((node.prefix or "") + f"<t:{int(instant.timestamp())}:{node.style}>")
                case scene.ZonedTime():
                    zoned = ZonedDateTime(datetime.fromisoformat(node.instant), node.timezone)
                    texts.append((node.prefix or "") + zoned.isoformat())
                case scene.Gallery(items=items):
                    if len(items) > self.limits.gallery_items or any(
                        len(item.description or "") > self.limits.gallery_item_description for item in items
                    ):
                        message = "built gallery exceeds its limits"
                        raise DrawInvariantError(message)
                    for item in items:
                        if item.asset_name is not None:
                            matches = [
                                use.value.key
                                for use in expected.resources.uses.values()
                                if isinstance(use.value, Asset) and use.value.name == item.asset_name
                            ]
                            if not matches:
                                message = "built gallery has an undeclared asset"
                                raise DrawInvariantError(message)
                            assets.update(matches)
                case scene.File():
                    assets.add(node.asset_key)
                    use = expected.resources.uses.get(ResourceIdentity("attachment", node.asset_key))
                    if (
                        use is None
                        or not isinstance(use.value, Asset)
                        or (node.name, node.media_type) != (use.value.name, use.value.media_type)
                    ):
                        message = "built file disagrees with its declared shared asset"
                        raise DrawInvariantError(message)
                case scene.Section(texts=children, accessory=accessory):
                    if not 1 <= len(children) <= self.limits.section_texts or not isinstance(
                        accessory,
                        scene.Thumbnail
                        | scene.Button
                        | scene.RoutedButton
                        | scene.Link
                        | scene.PremiumButton
                        | scene.Extension,
                    ):
                        message = "built thumbnail section violates its structure"
                        raise DrawInvariantError(message)
                    for child in children:
                        visit(child, in_panel=in_panel)
                    visit(accessory, in_panel=in_panel, slot="accessory")
                case scene.Thumbnail():
                    if len(node.description or "") > self.limits.gallery_item_description:
                        message = "built thumbnail description exceeds its limit"
                        raise DrawInvariantError(message)
                case scene.PremiumButton():
                    if node.sku_id <= 0 or DiscordCapability.ACTIONS_PREMIUM not in context.capabilities:
                        message = "built premium button lacks a valid SKU or capability"
                        raise DrawInvariantError(message)
                case scene.Separator():
                    pass
                case scene.Panel():
                    if in_panel:
                        message = "built V2 container is nested inside another container"
                        raise DrawInvariantError(message)
                    for child in node.children:
                        visit(child, in_panel=True, slot="panel")
                case _:  # pyright: ignore[reportUnnecessaryComparison]  # Validate external scenes.
                    message = "unexpected node in shared V2 composition"
                    raise DrawInvariantError(message)

        for node in body.children:
            visit(node, in_panel=False)
        actual = ResourceCost(
            {
                Axis.COMPONENTS: components,
                Axis.DISPLAY_TEXT: sum(map(len, texts)),
                Axis.ATTACHMENTS: sum(
                    isinstance(use.value, Asset) and use.value.url is None
                    for identity, use in expected.resources.uses.items()
                    if identity.kind == "attachment" and identity.key in assets
                ),
            }
        )
        if (
            actual != expected.cost
            or tuple(texts) != expected.text
            or body != expected.preparation
            or not actual.within(self.limits.capacities)
        ):
            message = "built V2 composition disagrees with evaluation"
            raise DrawInvariantError(message)
