"""Reusable interactions built from layout nodes and component state.

Menu, Decision, and the editors separate their transition rules from event
delivery. Call ``build_component`` to keep their state in a ComponentDriver, or use
RouteDriver to encode state into routed controls for a host to recover on each click.
Tabs and Wizard are directly mountable; their pure definitions live in ``machines``.
Browser, SearchPicker, and SourceRankedList share operation-backed browsing sessions;
Agreement is a component that collects approvals from named participants.

Widget commits accept values within the widget's state. Application callbacks decide how
to persist those values or perform business actions.
"""

from squid_ui_widgets import guards, machines, navigation
from squid_ui_widgets._actions import MachineKeySegment, PageDirection
from squid_ui_widgets._source_page import DEFAULT_LOADING_COPY, BrowseControls, LoadingCopy, PageOverflow
from squid_ui_widgets.agreement import (
    Agreement,
    AgreementLayout,
    AgreementParticipant,
    AgreementResolveHandler,
    AgreementView,
)
from squid_ui_widgets.browser import Browser, BrowserDetail, BrowserLayout, BrowserView
from squid_ui_widgets.browsing import BrowseSession, BrowseSnapshot
from squid_ui_widgets.collection import (
    CollectionChangeHandler,
    CollectionEditor,
    CollectionEntry,
    CollectionState,
)
from squid_ui_widgets.collection_view import CollectionRow, collection_view
from squid_ui_widgets.commit import CommitMode
from squid_ui_widgets.decision import (
    Decision,
    DecisionControls,
    DecisionHandler,
    DecisionLayout,
    DecisionOption,
    DecisionState,
    confirm,
)
from squid_ui_widgets.drivers import (
    ComponentDriver,
    FormValues,
    MachineControls,
    NestedAction,
    RouteDriver,
    RouteEncoder,
    ScopedDriver,
    StateMachine,
    TransitionEvent,
    TransitionHandler,
    TransitionRoute,
)
from squid_ui_widgets.editor import (
    Editor,
    EditorCommitHandler,
    EditorControls,
    EditorSection,
    EditorSectionState,
    EditorState,
    EditorValues,
)
from squid_ui_widgets.menu import Menu, MenuControls, MenuEntry, MenuLayout, MenuState
from squid_ui_widgets.multi_choice import (
    MultiChoice,
    MultiChoiceCommitHandler,
    MultiChoiceGroup,
    MultiChoiceState,
)
from squid_ui_widgets.navigation import Navigation
from squid_ui_widgets.ranked import RankedEntry, RankedList, RankedListLayout, RankedListState, RankedListView
from squid_ui_widgets.roster import (
    Roster,
    RosterEntry,
    RosterGroup,
    RosterOverflow,
    RosterPlacement,
    RosterSlot,
    RosterStatus,
    place_roster,
)
from squid_ui_widgets.search_picker import (
    SearchPicker,
    SearchPickerLayout,
    SearchPickerView,
    SearchPickHandler,
    SearchProvider,
)
from squid_ui_widgets.selection import Selection, SelectionControls, SelectionHandler
from squid_ui_widgets.source_ranked import SourceRankedList, SourceRankedListLayout, SourceRankedListView
from squid_ui_widgets.tabs import Tab, Tabs, TabsControls, TabsState
from squid_ui_widgets.tally import TallyOption, tally
from squid_ui_widgets.wizard import (
    REVIEW_STEP,
    Wizard,
    WizardAnswer,
    WizardAnswers,
    WizardControls,
    WizardFinishHandler,
    WizardReview,
    WizardState,
    WizardStep,
)

__all__ = [
    "DEFAULT_LOADING_COPY",
    "REVIEW_STEP",
    "Agreement",
    "AgreementLayout",
    "AgreementParticipant",
    "AgreementResolveHandler",
    "AgreementView",
    "BrowseControls",
    "BrowseSession",
    "BrowseSnapshot",
    "Browser",
    "BrowserDetail",
    "BrowserLayout",
    "BrowserView",
    "CollectionChangeHandler",
    "CollectionEditor",
    "CollectionEntry",
    "CollectionRow",
    "CollectionState",
    "CommitMode",
    "ComponentDriver",
    "Decision",
    "DecisionControls",
    "DecisionHandler",
    "DecisionLayout",
    "DecisionOption",
    "DecisionState",
    "Editor",
    "EditorCommitHandler",
    "EditorControls",
    "EditorSection",
    "EditorSectionState",
    "EditorState",
    "EditorValues",
    "FormValues",
    "LoadingCopy",
    "MachineControls",
    "MachineKeySegment",
    "Menu",
    "MenuControls",
    "MenuEntry",
    "MenuLayout",
    "MenuState",
    "MultiChoice",
    "MultiChoiceCommitHandler",
    "MultiChoiceGroup",
    "MultiChoiceState",
    "Navigation",
    "NestedAction",
    "PageDirection",
    "PageOverflow",
    "RankedEntry",
    "RankedList",
    "RankedListLayout",
    "RankedListState",
    "RankedListView",
    "Roster",
    "RosterEntry",
    "RosterGroup",
    "RosterOverflow",
    "RosterPlacement",
    "RosterSlot",
    "RosterStatus",
    "RouteDriver",
    "RouteEncoder",
    "ScopedDriver",
    "SearchPickHandler",
    "SearchPicker",
    "SearchPickerLayout",
    "SearchPickerView",
    "SearchProvider",
    "Selection",
    "SelectionControls",
    "SelectionHandler",
    "SourceRankedList",
    "SourceRankedListLayout",
    "SourceRankedListView",
    "StateMachine",
    "Tab",
    "Tabs",
    "TabsControls",
    "TabsState",
    "TallyOption",
    "TransitionEvent",
    "TransitionHandler",
    "TransitionRoute",
    "Wizard",
    "WizardAnswer",
    "WizardAnswers",
    "WizardControls",
    "WizardFinishHandler",
    "WizardReview",
    "WizardState",
    "WizardStep",
    "collection_view",
    "confirm",
    "guards",
    "machines",
    "navigation",
    "place_roster",
    "tally",
]
