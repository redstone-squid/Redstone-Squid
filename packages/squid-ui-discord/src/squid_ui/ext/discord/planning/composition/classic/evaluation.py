"""Realize a candidate as classic message content, embeds and action rows."""

from squid_i18n import tree
from squid_ui.authoring.presentations import FidelityEffect, SemanticRef
from squid_ui.content.assets import Asset
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.content.text import Text
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import ClassicLimits, DiscordAxis
from squid_ui.ext.discord.planning.composition.classic.validation import embed_text_size, message_cost
from squid_ui.ext.discord.planning.composition.controls import ButtonRows, ControlProjection
from squid_ui.ext.discord.planning.composition.projection import candidate_text, discord_sequence
from squid_ui.ext.discord.planning.realizations import CardRealization, ClassicContentRealization, PremiumRealization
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
    ControlRealization,
    DividerRealization,
    DownloadRealization,
    EntityRealization,
    FieldRealization,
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
    matrix_text,
    record_text,
)
from squid_ui.planning.resources import ResourceCost
from squid_ui.target_types import Axis


def _field_text(fields: list[scene.EmbedField] | tuple[scene.EmbedField, ...]) -> int:
    return sum(len(field.name) + len(field.value) for field in fields)


class ClassicEvaluation[RenderTargetT]:
    """Realizes one candidate as classic content, embeds and rows, collecting costs and violations."""

    def __init__(
        self,
        limits: ClassicLimits,
        candidate: CandidateComposition[RenderTargetT, Realization],
        context: PlanningContext,
    ) -> None:
        self.limits = limits
        self.candidate = candidate
        self.context = context
        self.texts: list[str] = []
        self.embeds: list[scene.Embed] = []
        self.rows: list[scene.ClassicRow] = []
        self.uses = [
            SharedUse.attachment(asset, ResourceCost({Axis.ATTACHMENTS: int(asset.url is None)}))
            for asset in context.assets
        ]
        self.violations: list[CandidateViolation] = []
        self.projection = ControlProjection(limits.components, context, self.violations)
        self.effects: list[FidelityEffect] = []
        self.interactions: set[SemanticRef] = set()
        self.scopes: dict[OccurrenceId, ResourceCost] = {}
        self.scoped_resources: dict[OccurrenceId, frozenset[ResourceIdentity]] = {}
        self.field_stack: list[list[scene.EmbedField]] = [[]]
        self.native_contents = 0

    def evaluate(self) -> Evaluation[Asset, scene.ClassicMessage]:
        candidate, limits = self.candidate, self.limits
        content: list[str] = []
        self._visit(candidate, content)
        body = scene.ClassicMessage("\n".join(content) or None, tuple(self.embeds), tuple(self.rows))
        resources = SharedResources.combine(self.uses)
        cost = message_cost(body)
        self.violations.extend(
            CapacityExceeded(candidate.offer.occurrence.identity, axis, used, capacity)
            for axis, used, capacity in (cost + resources.cost).over(limits.capacities)
        )
        return Evaluation(
            cost,
            resources,
            tuple(self.violations),
            tuple(self.effects),
            interactions=frozenset(self.interactions),
            preparation=body,
            text=tuple(self.texts),
            resource_axes=frozenset(limits.capacities),
            warnings=tuple(self.projection.warnings),
            scoped_costs=self.scopes,
            scoped_resources=self.scoped_resources,
        )

    def _cards(self, fields: list[scene.EmbedField], base: scene.Embed) -> None:
        size = max(1, self.limits.embeds.fields)
        if fields and self.limits.embeds.fields == 0:
            self.violations.append(
                ConstraintViolation(self.candidate.offer.occurrence.identity, "embed fields unavailable")
            )
        self.embeds.extend(
            (base if start == 0 else scene.Embed(colour=base.colour)).model_copy(
                update={"fields": tuple(fields[start : start + size])}
            )
            for start in range(0, max(1, len(fields)), size)
        )

    def _text(self, output: list[str], value: str) -> None:
        if value:
            output.append(value)
            self.texts.append(value)

    def _markdown(self, nodes: tuple[tree.Node, ...]) -> str:
        return tree.markdown(nodes, discord=True, escape=self.context.escape_text)

    def _limit(self, identity: OccurrenceId, name: str, used: int, capacity: int) -> None:
        if used > capacity:
            self.violations.append(LocalCapacityExceeded(identity, name, used, capacity))

    def _visit(
        self,
        part: CandidateComposition[RenderTargetT, Realization],
        output: list[str],
        *,
        embedded: bool = False,
        row: list[scene.Control] | None = None,
    ) -> None:
        self.context.work.consume()
        identity = part.offer.occurrence.identity
        start, embed_start, row_start, use_start = len(output), len(self.embeds), len(self.rows), len(self.uses)
        control_start = len(row) if row is not None else 0
        fields, field_start = self.field_stack[-1], len(self.field_stack[-1])
        self.effects.extend(part.offer.effects)
        if part.offer.interaction:
            self.interactions.update(part.offer.occurrence.sources)

        match part.offer.payload:
            case ClassicContentRealization(declarations=declarations):
                self.native_contents += 1
                if embedded or declarations > 1 or self.native_contents > 1:
                    self.violations.append(
                        ConstraintViolation(identity, "a message permits one top-level Content field")
                    )
                for child in part.children:
                    self._visit(child, output, embedded=embedded)
            case CardRealization(node=card) as layout:
                if embedded:
                    self.violations.append(ConstraintViolation(identity, "native cards cannot be nested"))
                slots: dict[SemanticRef, str] = {}
                for child in part.children:
                    pieces: list[str] = []
                    self._visit(child, pieces, embedded=True)
                    slots[child.offer.occurrence.reference] = "\n\n".join(pieces)
                if len(self.embeds) != embed_start or len(self.rows) != row_start:
                    self.violations.append(ConstraintViolation(identity, "card descriptions must contain text blocks"))
                card_title = slots[layout.title] if layout.title is not None else ""
                footer = slots[layout.footer] if layout.footer is not None else ""
                author = slots[layout.author] if layout.author is not None else ""
                card_description = slots[layout.description]
                entries = [
                    scene.EmbedField(
                        name=slots[name_ref],
                        value=slots[value_ref],
                        inline=field.inline,
                    )
                    for (name_ref, value_ref), field in zip(layout.fields, card.fields, strict=True)
                ]
                for name, size, cap in (
                    ("embed.title", len(card_title), self.limits.embeds.title),
                    ("embed.description", len(card_description), self.limits.embeds.description),
                    ("embed.footer", len(footer), self.limits.embeds.footer),
                    ("embed.author", len(author), self.limits.embeds.author),
                    ("embed.fields", len(entries), self.limits.embeds.fields),
                ):
                    self._limit(identity, name, size, cap)
                for entry in entries:
                    self._limit(identity, "embed.field_name", len(entry.name), self.limits.embeds.field_name)
                    self._limit(identity, "embed.field_value", len(entry.value), self.limits.embeds.field_value)
                    if not entry.name or not entry.value:
                        self.violations.append(ConstraintViolation(identity, "embed field needs a name and value"))
                media: dict[str, scene.EmbedMedia | None] = {}
                for name, item in (("image", card.image), ("thumbnail", card.thumbnail)):
                    if item is None:
                        media[name] = None
                        continue
                    url = item.url
                    if item.asset_name is not None:
                        matches = [asset for asset in self.context.assets if asset.name == item.asset_name]
                        if len(matches) != 1:
                            self.violations.append(
                                ConstraintViolation(identity, "embed media must match one declared attachment")
                            )
                        else:
                            self.uses.append(
                                SharedUse.attachment(
                                    matches[0],
                                    ResourceCost({Axis.ATTACHMENTS: 1}),
                                )
                            )
                        url = f"attachment://{item.asset_name}"
                    media_description = (
                        Text(item.description).document(self.context.localization).plain()
                        if item.description is not None
                        else None
                    )
                    media[name] = scene.EmbedMedia(url=url, description=media_description, asset_name=item.asset_name)
                timestamp = card.timestamp.instant if isinstance(card.timestamp, ZonedDateTime) else card.timestamp
                self.embeds.append(
                    scene.Embed(
                        title=card_title or None,
                        url=card.url,
                        description=card_description or None,
                        fields=tuple(entries),
                        footer=scene.EmbedFooter(text=footer, icon_url=card.footer.icon_url)
                        if card.footer and footer
                        else None,
                        author=scene.EmbedAuthor(name=author, url=card.author.url, icon_url=card.author.icon_url)
                        if card.author and author
                        else None,
                        colour=card.accent,
                        image=media["image"],
                        thumbnail=media["thumbnail"],
                        timestamp=timestamp.isoformat() if timestamp else None,
                    )
                )
            case FieldRealization(label=label, value=value):
                name, content = self._markdown(label), self._markdown(value)
                self._limit(identity, "embed.field_name", len(name), self.limits.embeds.field_name)
                self._limit(identity, "embed.field_value", len(content), self.limits.embeds.field_value)
                # Discord rejects a blank name or value. This character takes its place unseen.
                entry = scene.EmbedField(
                    name=name if name.strip() else "\N{ZERO WIDTH SPACE}",
                    value=content if content.strip() else "\N{ZERO WIDTH SPACE}",
                )
                if len(self.field_stack) == 1:
                    self._cards([entry], scene.Embed())
                else:
                    fields.append(entry)
                self.texts.extend((name, content))
            case FieldsRealization(notice=notice):
                entries: list[scene.EmbedField] = []
                self.field_stack.append(entries)
                for child in part.children:
                    self._visit(child, output, embedded=True)
                self.field_stack.pop()
                if embedded:
                    fields.extend(entries)
                elif entries:
                    self._cards(entries, scene.Embed())
                self._text(output, self._markdown(notice))
            case TextRealization() as payload:
                if embedded and part.offer.occurrence.placement is Placement.HEADER and payload.role == "heading":
                    self._text(output, self._markdown(payload.visible_nodes))
                else:
                    self._text(output, candidate_text(payload, self.context))
            case TextSequenceRealization() as sequence:
                self._text(output, discord_sequence(sequence, self.context.escape_text))
                for child in part.children:
                    self._visit(child, output, embedded=embedded)
            case TableRealization() as table:
                if table.form == TableForm.MATRIX:
                    self._text(output, matrix_text(table))
                else:
                    for nodes in record_text(table):
                        self._text(output, self._markdown(nodes))
            case PanelRealization() as panel:
                if not panel.framed:
                    if panel.thumbnail is not None:
                        self.violations.append(
                            UnsupportedCapability(identity, "thumbnail inside an enclosing classic embed")
                        )
                    for child in part.children:
                        self._visit(child, output, embedded=embedded)
                else:
                    if embedded:
                        self.violations.append(UnsupportedCapability(identity, "nested classic self.embeds"))
                    description: list[str] = []
                    entries = []
                    self.field_stack.append(entries)
                    title: list[str] = []
                    for index, child in enumerate(part.children):
                        self._visit(
                            child,
                            title if index == 0 and panel.kind in ("article", "section") else description,
                            embedded=True,
                        )
                    self.field_stack.pop()
                    heading = "\n".join(title)
                    self._limit(identity, "embed.title", len(heading), self.limits.embeds.title)
                    value = "\n".join(description)
                    self._limit(identity, "embed.description", len(value), self.limits.embeds.description)
                    self._cards(
                        entries,
                        scene.Embed(
                            title=heading or None,
                            description=value or None,
                            colour=panel.accent,
                            thumbnail=scene.EmbedMedia(url=panel.thumbnail) if panel.thumbnail is not None else None,
                        ),
                    )

            case (ControlRealization() | PremiumRealization()) as control:
                button = self.projection.button(control, identity)
                if row is None:
                    self.rows.append(scene.ClassicRow((button,)))
                else:
                    row.append(button)
            case (EntityRealization() | SelectRealization()) as menu:
                resolved, summary = self.projection.select(menu, identity)
                if summary is not None:
                    self._text(output, summary)
                self.rows.append(scene.ClassicRow((resolved,)))
                if isinstance(menu, SelectRealization):
                    for child in part.children:
                        self._visit(child, output, embedded=embedded)
            case ActionsRealization():
                packed = ButtonRows[scene.Control](
                    self.limits.components.row_buttons, lambda items: self.rows.append(scene.ClassicRow(items))
                )
                for child in part.children:
                    if isinstance(child.offer.payload, ControlRealization | PremiumRealization):
                        controls: list[scene.Control] = []
                        self._visit(child, output, embedded=embedded, row=controls)
                        for item in controls:
                            packed.append(item)
                    else:
                        packed.flush()
                        self._visit(child, output, embedded=embedded)
                packed.flush()
            case RowRealization():
                controls = []
                for child in part.children:
                    self._visit(child, output, embedded=embedded, row=controls)
                self._limit(identity, "row.buttons", len(controls), self.limits.components.row_buttons)
                if not controls:
                    self.violations.append(ConstraintViolation(identity, "row needs a button"))
                if controls:
                    self.rows.append(scene.ClassicRow(tuple(controls)))
            case ImageRealization(spoiler=True, source=source):
                # Embeds cannot hide an image, but a link in one shows no preview.
                hosted = source.url if isinstance(source, Asset) else source
                if hosted is None:
                    self.violations.append(UnsupportedCapability(identity, "attached spoiler images"))
                else:
                    label = Text(self.context.chrome.spoiler).document(self.context.localization).nodes
                    link = self._markdown((tree.Node("link", children=label, tag="a", attrs=(("href", hosted),)),))
                    self._limit(identity, "embed.description", len(link), self.limits.embeds.description)
                    self.texts.append(link)
                    self.embeds.append(scene.Embed(description=link))
            case ImageRealization() as image:
                asset = image.source if isinstance(image.source, Asset) else None
                if asset is not None:
                    self.uses.append(
                        SharedUse.attachment(
                            asset,
                            ResourceCost({Axis.ATTACHMENTS: int(asset.url is None)}),
                        )
                    )
                url = (asset.url or f"attachment://{asset.name}") if asset is not None else str(image.source)
                self._limit(identity, "embed.description", len(image.description), self.limits.embeds.description)
                if image.description:
                    self.texts.append(image.description)
                self.embeds.append(
                    scene.Embed(
                        description=image.description or None,
                        image=scene.EmbedMedia(
                            url=url,
                            description=image.description or None,
                            asset_name=asset.name if asset is not None else None,
                        ),
                    )
                )
            case DownloadRealization() as download:
                url = download.asset.url
                self.uses.append(
                    SharedUse.attachment(download.asset, ResourceCost({Axis.ATTACHMENTS: int(url is None)}))
                )
                label = download.label
                if not any(map(tree.plain, label)):
                    label = (tree.literal(download.asset.name),)
                if url is not None:
                    label = (tree.Node("link", children=label, tag="a", attrs=(("href", url),)),)
                self._text(output, self._markdown(label))
                self._text(output, self._markdown(download.description))
            case DividerRealization():
                self._text(output, "\n")
            case FlowRealization():
                for child in part.children:
                    self._visit(child, output, embedded=embedded, row=row)
            case unknown:
                self.violations.append(UnsupportedCapability(identity, type(unknown).__name__))
        shared = SharedResources.combine(self.uses[use_start:])
        self.scoped_resources[identity] = frozenset(shared.uses)
        self.scopes[identity] = (
            ResourceCost(
                {
                    DiscordAxis.CONTENT_TEXT: 0 if embedded else len("\n".join(output[start:])),
                    DiscordAxis.EMBED_TEXT: (len("\n".join(output[start:])) if embedded else 0)
                    + sum(embed_text_size(item) for item in self.embeds[embed_start:])
                    + _field_text(fields[field_start:]),
                    DiscordAxis.EMBEDS: len(self.embeds) - embed_start,
                    Axis.ROWS: len(self.rows) - row_start,
                    Axis.CONTROLS: sum(len(item.controls) for item in self.rows[row_start:])
                    + (len(row) - control_start if row is not None else 0),
                }
            )
            + shared.cost
        )
