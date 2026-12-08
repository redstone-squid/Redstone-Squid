"""Dispatch semantic occurrences to target-independent realization handlers."""

from dataclasses import replace
from typing import assert_never

from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    Alternatives,
    AtomicNode,
    TextPresentation,
)
from squid_ui.content.text import resolve_text
from squid_ui.native import NativeValue
from squid_ui.planning.composition import (
    ConstraintViolation,
    OfferDiscovery,
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
)
from squid_ui.planning.interaction_semantics import DisclosureToggle, ItemBack, ItemSummary, NavigationChoice
from squid_ui.planning.offers.content import (
    _alternatives_offers,
    _download_offers,
    _fallback_content_offers,
    _field_offers,
    _list_offers,
    _media_item_offers,
    _metric_offers,
    _optional_content_offers,
    _progress_bar_offers,
    _status_offers,
    _table_offers,
    _text_block_offers,
    _text_presentation_offers,
    _timestamp_offers,
    container_offers,
    line_offers,
    paragraph_offers,
)
from squid_ui.planning.offers.interactions import (
    _choice_rows_offers,
    _choices_offers,
    _details_offers,
    _disclosure_toggle_offers,
    _entity_picker_offers,
    _item_back_offers,
    _item_branch_offers,
    _item_summary_offers,
    _items_offers,
    _navigation_choice_offers,
    _navigation_offers,
    action_control_offers,
)
from squid_ui.planning.offers.policy import OfferPolicy, Offers, OfferScope
from squid_ui.planning.realizations import (
    DividerRealization,
    EntityRealization,
    Realization,
    ReferencedText,
    SelectRealization,
)
from squid_ui.planning.semantic_index import (
    FieldPart,
    ItemBranch,
    StructuralGroup,
    TableCell,
)


def semantic_offers[RenderTargetT](
    occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext, policy: OfferPolicy
) -> Offers[RenderTargetT]:
    """Propose every realization `policy` allows for one occurrence.

    Ancestors decide how much text the occurrence may use and whether it may be shortened or spill.
    The planner then chooses among the offers. An empty tuple means the occurrence has no visible
    form on this target; an `OfferDiscovery` also explains why some forms are unsupported.
    Menus that break a rule every target shares, such as a minimum above their option count,
    carry the problem as a rejection, so backends check only their native limits.
    """
    offers = _dispatch(occurrence, context, policy)
    domain = offers.offers if isinstance(offers, OfferDiscovery) else offers
    checked = tuple(_reject_malformed_control(offer) for offer in domain)
    return replace(offers, offers=checked) if isinstance(offers, OfferDiscovery) else checked


def _reject_malformed_control[RenderTargetT](
    offer: RealizationOffer[RenderTargetT, Realization],
) -> RealizationOffer[RenderTargetT, Realization]:
    match offer.payload:
        case SelectRealization(node=node) | EntityRealization(node=node):
            problems = node.problems()
        case _:
            return offer
    if not problems:
        return offer
    identity = offer.occurrence.identity
    return replace(
        offer, rejections=(*offer.rejections, *(ConstraintViolation(identity, problem) for problem in problems))
    )


def _dispatch[RenderTargetT](
    occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext, policy: OfferPolicy
) -> Offers[RenderTargetT]:
    context.work.consume()
    value = occurrence.graph.units[occurrence.reference].value
    scope = OfferScope.for_occurrence(occurrence, context, policy)
    text_capacity = scope.text_capacity

    if isinstance(value, NativeValue):
        return value.semantics.offers(value, scope)
    if isinstance(value, sem.Themed):
        context = replace(context, palette=value.palette)
    scope = replace(scope, context=context, text_capacity=text_capacity)
    match value:
        case adaptations.Budgeted(characters=adaptations.CharacterBudget()) | adaptations.Paged(chars=int()) if (
            not policy.character_budgets
        ):
            return ()
        case sem.FallbackContent():
            return _fallback_content_offers(scope, value)
        case adaptations.OptionalContent():
            return _optional_content_offers(scope, value)
        case Alternatives():
            return _alternatives_offers(scope, value)
        case sem.List():
            return _list_offers(scope, value)
        case TextPresentation():
            return _text_presentation_offers(scope, value)
        case ItemSummary():
            return _item_summary_offers(scope, value)
        case ItemBack():
            return _item_back_offers(scope, value)
        case ItemBranch():
            return _item_branch_offers(scope, value)
        case sem.Items():
            return _items_offers(scope, value)
        case DisclosureToggle():
            return _disclosure_toggle_offers(scope, value)
        case sem.Details():
            return _details_offers(scope, value)
        case NavigationChoice():
            return _navigation_choice_offers(scope, value)
        case sem.Navigation():
            return _navigation_offers(scope, value)
        case sem.Choices(rows=rows) if rows:
            return _choice_rows_offers(scope, value)
        case sem.EntityPicker():
            return _entity_picker_offers(scope, value)
        case sem.Choices() | sem.RoutedChoices():
            return _choices_offers(scope, value)
        case sem.Action() | sem.RoutedAction() | sem.Link() | sem.FormTrigger() | sem.Toggle():
            return action_control_offers(occurrence, context, value)
        case sem.Metric():
            return _metric_offers(scope, value)
        case sem.Timestamp() | sem.ZonedTimestamp():
            return _timestamp_offers(scope, value)
        case sem.Status():
            return _status_offers(scope, value)
        case sem.ProgressBar():
            return _progress_bar_offers(scope, value)
        case sem.Heading() | sem.Note() | sem.Code() | sem.Quote():
            return _text_block_offers(scope, value)
        case sem.Field():
            return _field_offers(scope, value)
        case sem.Divider():
            return (RealizationOffer(occurrence, "divider", DividerRealization()),)
        case sem.Lines():
            items = tuple(
                ReferencedText(ref, resolve_text(entry.content, context.localization).nodes)
                for ref in occurrence.graph.children.get(occurrence.reference, ())
                for entry in (occurrence.graph.units[ref].value,)
                if isinstance(entry, sem.Paragraph)
            )
            return line_offers(scope, items, value.separator)
        case sem.Paragraph():
            return paragraph_offers(scope, value)
        case (
            sem.Group()
            | sem.Stack()
            | sem.Section()
            | sem.Article()
            | sem.Aside()
            | sem.Fields()
            | sem.Media()
            | sem.Figure()
            | sem.Cluster()
            | sem.Themed()
            | sem.Actions()
            | sem.ActionRow()
            | adaptations.Truncated()
            | adaptations.Spilled()
            | adaptations.BestEffort()
            | adaptations.Intact()
            | sem.Paginated()
            | adaptations.Paged()
            | adaptations.Budgeted()
            | StructuralGroup()
            | adaptations.Unbreakable()
            | adaptations.KeepWithNext()
        ):
            return container_offers(scope, value)
        case sem.Table():
            return _table_offers(scope, value)
        case sem.MediaItem():
            return _media_item_offers(scope, value)
        case sem.Download():
            return _download_offers(scope, value)
        # The enclosing table, list, gallery, or field draws these parts in its own realization.
        case sem.Column() | sem.TableRow() | sem.ListItem() | TableCell() | FieldPart():
            return ()
        # Atomic nodes are realized only by rules a target supplies for them.
        case AtomicNode():
            return ()
    assert_never(value)
