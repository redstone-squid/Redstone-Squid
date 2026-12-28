"""Realize and measure candidate Components V2 scenes."""

from typing import cast

from squid_i18n import tree
from squid_ui.authoring.presentations import FidelityEffect, SemanticRef
from squid_ui.content.assets import Asset
from squid_ui.content.text import Markup
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.composition.constraints import button_violations, collapsible_violations
from squid_ui.ext.discord.planning.composition.controls import ButtonRows, ControlProjection
from squid_ui.ext.discord.planning.composition.projection import (
    candidate_text,
    discord_sequence,
    discord_text,
    discord_time_prefix,
)
from squid_ui.ext.discord.planning.composition.v2.sections import COMPONENT_COSTS, PreparedSection
from squid_ui.ext.discord.planning.native_extensions import NativeComposition, NativePlacement
from squid_ui.ext.discord.planning.realizations import (
    CardRealization,
    ClassicContentRealization,
    CollapsibleItemRealization,
    CollapsibleRealization,
    FileRealization,
    GalleryRealization,
    NativeSectionRealization,
    OpaqueRealization,
    OverflowRealization,
    PremiumRealization,
    SeparatorRealization,
    ThumbnailRealization,
)
from squid_ui.planning.composition import (
    CandidateComposition,
    CandidateViolation,
    CapacityExceeded,
    ConstraintViolation,
    Evaluation,
    LocalCapacityExceeded,
    OccurrenceId,
    Placement,
    PlanningContext,
    ResourceIdentity,
    SharedResources,
    SharedUse,
    UnsupportedCapability,
)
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
from squid_ui.planning.resources import ResourceCost
from squid_ui.target_types import Axis


class CandidateEvaluator[RenderTargetT]:
    """Scene and resource accounting for a single candidate traversal."""

    def __init__(self, limits: V2Limits, context: PlanningContext) -> None:
        self.limits = limits
        self.context = context
        self.texts: list[str] = []
        self.text_chars = 0
        self.scopes: dict[OccurrenceId, ResourceCost] = {}
        self.scoped_resources: dict[OccurrenceId, frozenset[ResourceIdentity]] = {}
        self.uses: list[SharedUse[object]] = [
            SharedUse.attachment(
                asset,
                ResourceCost({Axis.ATTACHMENTS: int(asset.url is None)}),
            )
            for asset in self.context.assets
        ]
        self.violations: list[CandidateViolation] = []
        self.projection = ControlProjection(limits.components, context, self.violations)
        self.effects: list[FidelityEffect] = []
        self.interactions: set[SemanticRef] = set()
        self.components = 0
        self.native_contracts: dict[str, NativeComposition] = {}

    def text(self, nodes: tuple[tree.Node, ...]) -> tuple[scene.Node, ...]:
        return self.rendered_text(tree.markdown(nodes, discord=True, escape=self.context.escape_text))

    def rendered_text(self, rendered: str) -> tuple[scene.Node, ...]:
        self.text_chars += len(rendered)
        if rendered:
            self.components += 1
            self.texts.append(rendered)
            return (scene.Text(rendered, Markup.DISCORD_MARKDOWN),)
        return ()

    def realize(
        self,
        part: CandidateComposition[RenderTargetT, Realization],
        *,
        in_panel: bool,
        in_row: bool = False,
        in_accessory: bool = False,
    ) -> tuple[scene.Node, ...]:
        self.context.work.consume()
        self.effects.extend(part.offer.effects)
        if part.offer.interaction:
            self.interactions.update(part.offer.occurrence.sources)
        match part.offer.payload:
            case OpaqueRealization(node=node, resource=resource, composition=native):
                slot: NativePlacement = (
                    "accessory" if in_accessory else "row" if in_row else "panel" if in_panel else "root"
                )
                if slot not in native.placements:
                    self.violations.append(
                        ConstraintViolation(part.offer.occurrence.identity, f"native extension placement: {slot}")
                    )
                self.components += native.contract.cost.get(Axis.COMPONENTS)
                self.text_chars += native.contract.cost.get(Axis.DISPLAY_TEXT)
                self.texts.extend(native.text)
                self.uses.extend(native.resources)
                self.uses.append(resource)
                self.native_contracts[resource.identity.key] = native
                return (node,)
            case NativeSectionRealization():
                identity = part.offer.occurrence.identity
                self.components += 1
                children = tuple(node for child in part.children[:-1] for node in self.visit(child, in_panel=in_panel))
                accessories = self.visit(part.children[-1], in_panel=in_panel, in_row=True, in_accessory=True)
                if (
                    not 1 <= len(children) <= self.limits.section_texts
                    or len(part.children) - 1 > self.limits.section_texts
                    or any(not isinstance(node, scene.Text) for node in children)
                ):
                    self.violations.append(ConstraintViolation(identity, "section text slots exceed native limits"))
                if len(accessories) != 1 or not isinstance(accessories[0], scene.Thumbnail | scene.RowItem):
                    self.violations.append(ConstraintViolation(identity, "section needs one accessory"))
                    return ()
                return (
                    scene.Section(tuple(node for node in children if isinstance(node, scene.Text)), accessories[0]),
                )
            case OverflowRealization(groups=groups):
                self.components += 1 if in_row else 2
                controls = iter(
                    [node for child in part.children for node in self.visit(child, in_panel=in_panel, in_row=True)]
                )
                menu = scene.OverflowMenu(
                    tuple(
                        scene.OverflowGroup(
                            tuple(
                                scene.OverflowItem(cast(scene.Button, next(controls)), description)
                                for description in descriptions
                            ),
                            label,
                        )
                        for label, descriptions in groups
                    )
                )
                self.check_overflow(menu, part.offer.occurrence.identity)
                return (menu,) if in_row else (scene.Row((menu,)),)
            case CollapsibleRealization():
                self.components += 1
                items: list[scene.CollapsibleItem] = []
                for child in part.children:
                    item = child.offer.payload
                    assert isinstance(item, CollapsibleItemRealization)
                    contents = self.visit(child, in_panel=in_panel)
                    items.append(scene.CollapsibleItem(item.label, contents, item.description, item.expanded))
                collapsible = scene.Collapsible(tuple(items))
                self.violations.extend(collapsible_violations(collapsible, self.limits, part.offer.occurrence.identity))
                return (collapsible,)
            case CollapsibleItemRealization():
                # Items accept the same native extensions as a panel.
                return tuple(node for child in part.children for node in self.visit(child, in_panel=True))
            case ThumbnailRealization(node=node):
                self.components += 1
                if not in_row:
                    self.violations.append(
                        ConstraintViolation(part.offer.occurrence.identity, "thumbnail needs a section")
                    )
                if len(node.description or "") > self.limits.gallery_item_description:
                    self.violations.append(
                        LocalCapacityExceeded(
                            part.offer.occurrence.identity,
                            "thumbnail.description",
                            len(node.description or ""),
                            self.limits.gallery_item_description,
                        )
                    )
                return (node,)
            case SeparatorRealization(node=node):
                self.components += 1
                return (node,)
            case (ControlRealization() | PremiumRealization()) as control:
                self.components += 1 if in_row else 2
                button = self.projection.button(control, part.offer.occurrence.identity)
                return (button,) if in_row else (scene.Row((button,)),)
            case ActionsRealization(more=more):
                return self.action_rows(part, more, in_panel=in_panel)
            case RowRealization():
                return self.button_row(part, in_panel=in_panel, in_accessory=in_accessory)
            case (EntityRealization() | SelectRealization()) as menu:
                resolved, summary = self.projection.select(menu, part.offer.occurrence.identity)
                self.components += 2
                if isinstance(menu, EntityRealization):
                    return (resolved,)
                overview = self.rendered_text(summary) if summary is not None else ()
                return (
                    *overview,
                    resolved,
                    *(item for child in part.children for item in self.visit(child, in_panel=in_panel)),
                )
            case TextSequenceRealization() as sequence:
                rendered = discord_sequence(sequence, self.context.escape_text)
                return (
                    *self.rendered_text(rendered),
                    *(node for child in part.children for node in self.visit(child, in_panel=in_panel)),
                )
            case TimeRealization() as time:
                self.rendered_text(discord_text(time, self.context.escape_text))
                prefix = discord_time_prefix(time, self.context.escape_text) or None
                return (
                    scene.Time(instant=time.instant.isoformat(), style=time.style or "f", prefix=prefix)
                    if time.timezone is None
                    else scene.ZonedTime(instant=time.instant.isoformat(), timezone=time.timezone, prefix=prefix),
                )
            case TextRealization() as payload:
                return (
                    *self.rendered_text(candidate_text(payload, self.context)),
                    *(node for child in part.children for node in self.visit(child, in_panel=in_panel)),
                )
            case TableRealization() as table:
                self.context.work.consume(len(table.columns) + sum(1 + len(row.cells) for row in table.rows))
                if table.form == TableForm.MATRIX:
                    return self.rendered_text(matrix_text(table))
                if table.form != TableForm.RECORDS:
                    self.violations.append(UnsupportedCapability(part.offer.occurrence.identity, "native table"))
                return tuple(node for row in record_text(table) for node in self.text(row))
            case FileRealization(node=node):
                identity = part.offer.occurrence.identity
                matches = [asset for asset in self.context.assets if asset.key == node.asset_key]
                if len(matches) != 1 or (node.name, node.media_type) != (matches[0].name, matches[0].media_type):
                    self.violations.append(ConstraintViolation(identity, "file must match one declared asset"))
                    self.components += 1
                    return (node,)
                return (self.file(node, matches[0], identity),)
            case GalleryRealization() as gallery:
                return self.gallery(gallery, part.offer.occurrence.identity)
            case ImageRealization() as media:
                self.components += 1
                if len(media.description) > self.limits.gallery_item_description:
                    self.violations.append(
                        LocalCapacityExceeded(
                            part.offer.occurrence.identity,
                            "image.description",
                            len(media.description),
                            self.limits.gallery_item_description,
                        )
                    )
                if not in_accessory and self.limits.gallery_items < 1:
                    self.violations.append(
                        LocalCapacityExceeded(
                            part.offer.occurrence.identity, "gallery.items", 1, self.limits.gallery_items
                        )
                    )
                asset = media.source if isinstance(media.source, Asset) else None
                if asset is not None:
                    self.uses.append(
                        SharedUse.attachment(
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
                caption = download.label + ((tree.literal("\n"), *download.description) if download.description else ())
                file = scene.File(
                    asset_key=download.asset.key,
                    name=download.asset.name,
                    media_type=download.asset.media_type,
                    spoiler=download.spoiler,
                )
                return (*self.text(caption), self.file(file, download.asset, part.offer.occurrence.identity))
            case PanelRealization() as panel:
                self.components += int(panel.framed)
                if in_panel and panel.framed:
                    self.violations.append(ConstraintViolation(part.offer.occurrence.identity, "nested V2 container"))
                children = tuple(
                    node for child in part.children for node in self.visit(child, in_panel=in_panel or panel.framed)
                )
                if panel.thumbnail is not None:
                    if not children or not isinstance(children[0], scene.Text):
                        self.violations.append(
                            ConstraintViolation(part.offer.occurrence.identity, "thumbnail needs a heading")
                        )
                    else:
                        self.components += 2
                        if self.limits.section_texts < 1:
                            self.violations.append(
                                LocalCapacityExceeded(
                                    part.offer.occurrence.identity, "section.texts", 1, self.limits.section_texts
                                )
                            )
                        children = (scene.Section((children[0],), scene.Thumbnail(panel.thumbnail)), *children[1:])
                return (scene.Panel(children, panel.accent, panel.spoiler),) if panel.framed else children
            case FieldsRealization(notice=notice):
                return (
                    *(node for child in part.children for node in self.visit(child, in_panel=in_panel)),
                    *self.text(notice),
                )
            case PreparedSection() as prepared if len(part.children) == 2:
                label, row = part.children
                # A partition can select a fragment of the originally prepared subtree.
                if (
                    label.offer.payload == prepared.label
                    and isinstance(row.offer.payload, RowRealization)
                    and len(row.children) == 1
                    and (button := row.children[0]).offer.payload == prepared.control
                ):
                    content = prepared.section.texts[0].content
                    self.context.work.consume(3)
                    self.components += 3
                    self.text_chars += len(content)
                    self.texts.append(content)
                    self.interactions.update(button.offer.occurrence.sources)
                    if self.context.measure_scopes:
                        for child, cost in (
                            (label, prepared.text_cost),
                            (row, COMPONENT_COSTS[1]),
                            (button, COMPONENT_COSTS[1]),
                        ):
                            self.scopes[child.offer.occurrence.identity] = cost
                            self.scoped_resources[child.offer.occurrence.identity] = frozenset()
                    return (prepared.section,)
                return self.cluster_nodes(part, in_panel)
            case ClusterRealization() if len(part.children) > 1:
                return self.cluster_nodes(part, in_panel)
            case FigureRealization() if in_accessory:
                return tuple(
                    node for child in part.children for node in self.visit(child, in_panel=in_panel, in_accessory=True)
                )
            case DividerRealization():
                self.components += 1
                return (scene.Separator(),)
            case FlowRealization():
                return tuple(node for child in part.children for node in self.visit(child, in_panel=in_panel))
            case CardRealization() | ClassicContentRealization():
                self.violations.append(
                    UnsupportedCapability(part.offer.occurrence.identity, "classic message structure")
                )
                return ()
            case unknown:  # pyright: ignore[reportUnnecessaryComparison]  # Exhaustiveness check.
                self.violations.append(
                    UnsupportedCapability(
                        part.offer.occurrence.identity, f"native realization {type(unknown).__name__}"
                    )
                )
                return ()

    def check_overflow(self, menu: scene.OverflowMenu, identity: OccurrenceId) -> None:
        self.violations.extend(
            ConstraintViolation(identity, problem) for problem in self.limits.overflow_problems(menu.outline)
        )

    def action_rows(
        self,
        part: CandidateComposition[RenderTargetT, Realization],
        more: tuple[tuple[str | None, frozenset[SemanticRef]], ...],
        *,
        in_panel: bool,
    ) -> tuple[scene.Node, ...]:
        output: list[scene.Node] = []

        def emit(items: tuple[scene.RowItem, ...]) -> None:
            output.append(scene.Row(items))
            self.components += 1

        packed = ButtonRows(self.limits.components.row_buttons, emit)
        folded: list[list[scene.OverflowItem]] = [[] for _ in more]

        def pack_menu() -> None:
            # A page may hold only some of the groups.
            groups = tuple(
                scene.OverflowGroup(tuple(items), label)
                for items, (label, _) in zip(folded, more, strict=True)
                if items
            )
            if not groups:
                return
            for items in folded:
                items.clear()
            menu = scene.OverflowMenu(groups)
            self.components += 1
            self.check_overflow(menu, part.offer.occurrence.identity)
            packed.append(menu)

        for child in part.children:
            if child.offer.occurrence.placement == Placement.NAVIGATION:
                # The menu belongs with the actions, and page controls cost the same on every page.
                pack_menu()
            reference = child.offer.occurrence.reference
            group = next(
                (items for items, (_, members) in zip(folded, more, strict=True) if reference in members), None
            )
            if isinstance(child.offer.payload, ActionsRealization):
                packed.flush()
            for item in self.visit(child, in_panel=in_panel, in_row=True):
                if group is not None and isinstance(item, scene.Button | scene.RoutedButton | scene.Link):
                    group.append(scene.OverflowItem(item))
                elif isinstance(item, scene.RowItem):
                    packed.append(item)
                else:
                    packed.flush()
                    output.append(item)
        pack_menu()
        packed.flush()
        return tuple(output)

    def button_row(
        self, part: CandidateComposition[RenderTargetT, Realization], *, in_panel: bool, in_accessory: bool
    ) -> tuple[scene.Node, ...]:
        self.components += int(not in_accessory)
        if not part.children:
            self.violations.append(ConstraintViolation(part.offer.occurrence.identity, "row needs a button"))
        if len(part.children) > self.limits.components.row_buttons:
            self.violations.append(
                LocalCapacityExceeded(
                    part.offer.occurrence.identity,
                    "row.buttons",
                    len(part.children),
                    self.limits.components.row_buttons,
                )
            )
        items: list[scene.RowItem] = []
        for child in part.children:
            for item in self.visit(child, in_panel=in_panel, in_row=True):
                if not isinstance(item, scene.RowItem):
                    message = "navigation row contains a non-button"
                    raise DrawInvariantError(message)
                items.append(item)
        return tuple(items) if in_accessory else (scene.Row(tuple(items)),)

    def file(self, node: scene.File, asset: Asset, identity: OccurrenceId) -> scene.File | scene.Row:
        """A file component uses an upload. A hosted file needs a link in its own row."""
        url = asset.url
        self.uses.append(SharedUse.attachment(asset, ResourceCost({Axis.ATTACHMENTS: int(url is None)})))
        if url is None:
            self.components += 1
            return node
        if node.spoiler:
            self.violations.append(ConstraintViolation(identity, "a hosted download link cannot hide a spoiler"))
        link = scene.Link(node.name, url)
        self.violations.extend(button_violations(link, self.limits.components, identity))
        self.components += 2
        return scene.Row((link,))

    def gallery(self, gallery: GalleryRealization, identity: OccurrenceId) -> tuple[scene.Node, ...]:
        if (not gallery.items and not gallery.collection) or self.limits.gallery_items < 1:
            self.violations.append(ConstraintViolation(identity, "gallery needs an item and positive capacity"))
        if not gallery.collection and len(gallery.items) > self.limits.gallery_items:
            self.violations.append(
                LocalCapacityExceeded(identity, "gallery.items", len(gallery.items), self.limits.gallery_items)
            )
        for index, gallery_item in enumerate(gallery.items):
            self.context.work.consume()
            if len(gallery_item.description or "") > self.limits.gallery_item_description:
                self.violations.append(
                    LocalCapacityExceeded(
                        identity,
                        "gallery.description",
                        len(gallery_item.description or ""),
                        self.limits.gallery_item_description,
                    )
                )
            if gallery_item.asset_name is not None:
                source = gallery.assets[index] if gallery.assets else None
                matches = (
                    [source]
                    if source is not None
                    else [asset for asset in self.context.assets if asset.name == gallery_item.asset_name]
                )
                if len(matches) != 1 or gallery_item.url != f"attachment://{gallery_item.asset_name}":
                    self.violations.append(
                        ConstraintViolation(identity, "gallery image must match one declared attachment")
                    )
                else:
                    self.uses.append(
                        SharedUse.attachment(
                            matches[0],
                            ResourceCost({Axis.ATTACHMENTS: 1}),
                        )
                    )
            elif gallery_item.url.startswith("attachment://"):
                self.violations.append(ConstraintViolation(identity, "gallery attachment needs its asset name"))
        size = max(1, self.limits.gallery_items) if gallery.collection else max(1, len(gallery.items))
        galleries = tuple(
            scene.Gallery(gallery.items[start : start + size]) for start in range(0, len(gallery.items), size)
        )
        self.components += len(galleries)
        return galleries

    def cluster_nodes(
        self, part: CandidateComposition[RenderTargetT, Realization], in_panel: bool
    ) -> tuple[scene.Node, ...]:
        *body, tail = part.children
        children = tuple(node for child in body for node in self.visit(child, in_panel=in_panel))
        section_texts = tuple(node for node in children if isinstance(node, scene.Text))
        if len(section_texts) != len(children) or not 1 <= len(children) <= self.limits.section_texts:
            return (*children, *self.visit(tail, in_panel=in_panel))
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
                return (*children, *self.visit(tail, in_panel=in_panel))
        (accessory,) = self.visit(tail, in_panel=in_panel, in_accessory=True)
        assert isinstance(accessory, scene.Button | scene.RoutedButton | scene.Link | scene.Thumbnail)
        self.components += 1
        return (scene.Section(section_texts, accessory),)

    def visit(
        self,
        part: CandidateComposition[RenderTargetT, Realization],
        *,
        in_panel: bool,
        in_row: bool = False,
        in_accessory: bool = False,
    ) -> tuple[scene.Node, ...]:
        if not self.context.measure_scopes:
            return self.realize(part, in_panel=in_panel, in_row=in_row, in_accessory=in_accessory)
        components_before, text_before, uses_before = self.components, self.text_chars, len(self.uses)
        nodes = self.realize(part, in_panel=in_panel, in_row=in_row, in_accessory=in_accessory)
        # An asset used by a sibling still counts within this subtree's budget.
        shared = SharedResources.combine(self.uses[uses_before:])
        self.scoped_resources[part.offer.occurrence.identity] = frozenset(shared.uses)
        self.scopes[part.offer.occurrence.identity] = (
            ResourceCost(
                {Axis.COMPONENTS: self.components - components_before, Axis.DISPLAY_TEXT: self.text_chars - text_before}
            )
            + shared.cost
        )
        return nodes

    def evaluate(
        self, candidate: CandidateComposition[RenderTargetT, Realization]
    ) -> Evaluation[object, scene.ComponentsV2]:
        preparation = scene.ComponentsV2(self.visit(candidate, in_panel=False))
        resources = SharedResources.combine(self.uses)
        additive = ResourceCost({Axis.COMPONENTS: self.components, Axis.DISPLAY_TEXT: sum(map(len, self.texts))})
        self.violations.extend(
            CapacityExceeded(candidate.offer.occurrence.identity, axis, used, capacity)
            for axis, used, capacity in (additive + resources.cost).over(self.limits.capacities)
        )
        return Evaluation(
            additive,
            resources,
            tuple(self.violations),
            tuple(self.effects),
            interactions=frozenset(self.interactions),
            preparation=preparation,
            text=tuple(self.texts),
            resource_axes=frozenset({Axis.COMPONENTS, Axis.DISPLAY_TEXT, Axis.ATTACHMENTS}),
            warnings=tuple(self.projection.warnings),
            scoped_costs=self.scopes,
            scoped_resources=self.scoped_resources,
            validation=self.native_contracts,
        )
