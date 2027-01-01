"""Display names for domain values, shared by the bot and the website.

Each value has exactly one translated label here. `scripts/export_contracts.py` writes every
label in every locale to `contracts/vocabulary.json`, which the website compiles into typed
functions, so adding an enum member means adding its label here.
"""

from collections.abc import Mapping

from squid.core.builds.domain.credits import CreditRole
from squid.core.builds.domain.models import (
    BuildKind,
    BuildStatus,
    DoorOrientation,
    ExtenderDirectionLiteral,
    RestrictionTypeLiteral,
)
from squid.core.builds.domain.opening_filter import OpeningShape
from squid.core.builds.form import SubmissionOrigin
from squid.core.conversations.reasons import REASONS
from squid.core.i18n import tr
from squid.core.records.domain.models import RecordCriterion, RecordFact, RecordVersionShortcut
from squid.core.schematics.domain.flight import Flight
from squid.core.schematics.domain.models import SchematicLicense
from squid.core.tags.domain import PatternGroup
from squid_i18n import Text

RECORD_CRITERIA: Mapping[RecordCriterion, Text] = {
    RecordCriterion.FIRST: tr(t"vocabulary-criterion-first = First"),
    RecordCriterion.FASTEST: tr(t"vocabulary-criterion-fastest = Fastest"),
    RecordCriterion.SMALLEST: tr(t"vocabulary-criterion-smallest = Smallest"),
    RecordCriterion.FASTEST_SMALLEST: tr(t"vocabulary-criterion-fastest-smallest = Fastest Smallest"),
    RecordCriterion.FRONTIER: tr(t"vocabulary-criterion-frontier = Speed-Size Frontier"),
    RecordCriterion.SMALLEST_FASTEST: tr(t"vocabulary-criterion-smallest-fastest = Smallest Fastest"),
}

BUILD_KINDS: Mapping[BuildKind, Text] = {
    BuildKind.DOOR: tr(t"vocabulary-build-kind-door = Door"),
    BuildKind.ENTRANCE: tr(t"vocabulary-build-kind-entrance = Entrance"),
    BuildKind.EXTENDER: tr(t"vocabulary-build-kind-extender = Piston extender"),
    BuildKind.UTILITY: tr(t"vocabulary-build-kind-utility = Utility"),
    BuildKind.FLYING_MACHINE: tr(t"vocabulary-build-kind-flying-machine = Flying machine"),
    BuildKind.OTHER: tr(t"vocabulary-build-kind-other = Other"),
}

VERSION_SCOPES: Mapping[RecordVersionShortcut, Text] = {
    RecordVersionShortcut.ALL_TIME: tr(t"vocabulary-version-scope-all-time = All time"),
    RecordVersionShortcut.UP_TO_DATE: tr(t"vocabulary-version-scope-up-to-date = Latest"),
}

OPENING_SHAPES: Mapping[OpeningShape, Text] = {
    OpeningShape.SQUARE: tr(t"vocabulary-opening-shape-square = Square"),
    OpeningShape.WIDE: tr(t"vocabulary-opening-shape-wide = Wide"),
    OpeningShape.TALL: tr(t"vocabulary-opening-shape-tall = Tall"),
}

DOOR_TYPES: Mapping[DoorOrientation, Text] = {
    "Door": tr(t"vocabulary-door-orientation-door = Door"),
    "Skydoor": tr(t"vocabulary-door-orientation-skydoor = Skydoor"),
    "Trapdoor": tr(t"vocabulary-door-orientation-trapdoor = Trapdoor"),
}

EXTENDER_DIRECTIONS: Mapping[ExtenderDirectionLiteral, Text] = {
    "Horizontal": tr(t"vocabulary-extender-direction-horizontal = Horizontal"),
    "Upward": tr(t"vocabulary-extender-direction-upward = Upward"),
    "Downward": tr(t"vocabulary-extender-direction-downward = Downward"),
}

FLIGHTS: Mapping[Flight, Text] = {
    Flight.HORIZONTAL: tr(t"vocabulary-flight-horizontal = Horizontal"),
    Flight.HORIZONTAL_2_WAY: tr(t"vocabulary-flight-horizontal-2-way = 2-way Horizontal"),
    Flight.HORIZONTAL_4_WAY: tr(t"vocabulary-flight-horizontal-4-way = 4-way Horizontal"),
    Flight.UPWARD: tr(t"vocabulary-flight-upward = Upward"),
    Flight.DOWNWARD: tr(t"vocabulary-flight-downward = Downward"),
    Flight.VERTICAL_2_WAY: tr(t"vocabulary-flight-vertical-2-way = 2-way Vertical"),
    Flight.DIAGONAL: tr(t"vocabulary-flight-diagonal = Diagonal"),
    Flight.DIAGONAL_2_WAY: tr(t"vocabulary-flight-diagonal-2-way = 2-way Diagonal"),
}

RESTRICTION_TYPES: Mapping[RestrictionTypeLiteral, Text] = {
    "wiring-placement": tr(t"vocabulary-restriction-type-wiring-placement = Wiring placement"),
    "animated": tr(t"vocabulary-restriction-type-animated = Animation"),
    "component": tr(t"vocabulary-restriction-type-component = Components"),
    "miscellaneous": tr(t"vocabulary-restriction-type-miscellaneous = Miscellaneous"),
}

PATTERN_GROUPS: Mapping[PatternGroup, Text] = {
    PatternGroup.MODIFIER: tr(t"vocabulary-pattern-group-modifier = Modifiers"),
    PatternGroup.DOOR_BLOCK_ARRANGEMENT: tr(
        t"vocabulary-pattern-group-door-block-arrangement = Door block arrangement"
    ),
    PatternGroup.DOOR_BLOCK_COMPOSITION: tr(t"vocabulary-pattern-group-door-block-composition = Door block material"),
    PatternGroup.HALLWAY_ARRANGEMENT: tr(t"vocabulary-pattern-group-hallway-arrangement = Hallway shape"),
    PatternGroup.HALLWAY_COMPOSITION: tr(t"vocabulary-pattern-group-hallway-composition = Hallway material"),
}

RECORD_FACTS: Mapping[RecordFact, Text] = {
    RecordFact.COMPLETION_AT: tr(t"vocabulary-record-fact-completion = Completion date"),
    RecordFact.FIXED_VOLUME: tr(t"vocabulary-record-fact-volume = Volume"),
    RecordFact.OPENING: tr(t"vocabulary-record-fact-opening = Opening time"),
    RecordFact.OPENING_VISIBLE: tr(t"vocabulary-record-fact-opening-visible = Visible opening time"),
    RecordFact.CLOSING: tr(t"vocabulary-record-fact-closing = Closing time"),
    RecordFact.CLOSING_VISIBLE: tr(t"vocabulary-record-fact-closing-visible = Visible closing time"),
    RecordFact.OPENING_RESET: tr(t"vocabulary-record-fact-opening-reset = Opening reset time"),
    RecordFact.CLOSING_RESET: tr(t"vocabulary-record-fact-closing-reset = Closing reset time"),
    RecordFact.RETRACTION: tr(t"vocabulary-record-fact-retraction = Retraction time"),
    RecordFact.EXTENSION: tr(t"vocabulary-record-fact-extension = Extension time"),
    RecordFact.RETRACTION_RESET: tr(t"vocabulary-record-fact-retraction-reset = Retraction reset time"),
    RecordFact.EXTENSION_RESET: tr(t"vocabulary-record-fact-extension-reset = Extension reset time"),
    RecordFact.SPEED: tr(t"vocabulary-record-fact-speed = Speed"),
}

BUILD_STATUSES: Mapping[BuildStatus, Text] = {
    BuildStatus.PENDING: tr(t"vocabulary-build-status-pending = Pending"),
    BuildStatus.APPROVED: tr(t"vocabulary-build-status-approved = Approved"),
    BuildStatus.REJECTED: tr(t"vocabulary-build-status-rejected = Rejected"),
}

CREDIT_ROLES: Mapping[CreditRole, Text] = {
    CreditRole.CREATOR: tr(t"vocabulary-credit-role-creator = Creator"),
    CreditRole.DESIGNER: tr(t"vocabulary-credit-role-designer = Designer"),
    CreditRole.LAYOUT: tr(t"vocabulary-credit-role-layout = Layout"),
    CreditRole.CONTRIBUTOR: tr(t"vocabulary-credit-role-contributor = Contributor"),
}

SUBMISSION_ORIGINS: Mapping[SubmissionOrigin, Text] = {
    SubmissionOrigin.DISCORD: tr(t"vocabulary-submission-origin-discord = Discord"),
    SubmissionOrigin.WEB: tr(t"vocabulary-submission-origin-web = Website"),
    SubmissionOrigin.CLI: tr(t"vocabulary-submission-origin-cli = Command line"),
    SubmissionOrigin.PAPER: tr(t"vocabulary-submission-origin-paper = Paper plugin"),
    SubmissionOrigin.FABRIC: tr(t"vocabulary-submission-origin-fabric = Fabric mod"),
}

RECORD_STATES: Mapping[str, Text] = {
    "current": tr(t"vocabulary-record-state-current = Current"),
    "retired": tr(t"vocabulary-record-state-retired = Retired"),
}

TIMING_LABELS: Mapping[str, Text] = {
    "opening_time": RECORD_FACTS[RecordFact.OPENING],
    "visible_opening_time": RECORD_FACTS[RecordFact.OPENING_VISIBLE],
    "closing_time": RECORD_FACTS[RecordFact.CLOSING],
    "visible_closing_time": RECORD_FACTS[RecordFact.CLOSING_VISIBLE],
    "opening_reset_time": RECORD_FACTS[RecordFact.OPENING_RESET],
    "closing_reset_time": RECORD_FACTS[RecordFact.CLOSING_RESET],
    "extension_time": RECORD_FACTS[RecordFact.EXTENSION],
    "retraction_time": RECORD_FACTS[RecordFact.RETRACTION],
    "extension_reset_time": RECORD_FACTS[RecordFact.EXTENSION_RESET],
    "retraction_reset_time": RECORD_FACTS[RecordFact.RETRACTION_RESET],
}

# Built-in search fields by query name. Fields added by data tags are named by their tag.
SEARCH_FIELDS: Mapping[str, Text] = {
    "title": tr(t"vocabulary-search-field-title = Title"),
    "name": tr(t"vocabulary-search-field-name = Name"),
    "subtitle": tr(t"vocabulary-search-field-subtitle = Subtitle"),
    "description": tr(t"vocabulary-search-field-description = Description"),
    "tag": tr(t"vocabulary-search-field-tag = Tag"),
    "restriction": tr(t"vocabulary-search-field-restriction = Restriction"),
    "type": tr(t"vocabulary-search-field-type = Type"),
    "pattern": tr(t"vocabulary-search-field-pattern = Pattern"),
    "creator": tr(t"vocabulary-search-field-creator = Creator"),
    "version": tr(t"vocabulary-search-field-version = Version"),
    "status": tr(t"vocabulary-search-field-status = Status"),
    "kind": tr(t"vocabulary-search-field-kind = Kind"),
    "criterion": tr(t"vocabulary-search-field-criterion = Record criterion"),
    "version_scope": tr(t"vocabulary-search-field-version-scope = Version scope"),
    "record_version": tr(t"vocabulary-search-field-record-version = Record version"),
    "record_state": tr(t"vocabulary-search-field-record-state = Record state"),
    "former_holder": tr(t"vocabulary-search-field-former-holder = Former holder"),
    "tied": tr(t"vocabulary-search-field-tied = Tied build"),
    "volume": RECORD_FACTS[RecordFact.FIXED_VOLUME],
    "width": tr(t"vocabulary-search-field-width = Width"),
    "height": tr(t"vocabulary-search-field-height = Height"),
    "depth": tr(t"vocabulary-search-field-depth = Depth"),
    "door_width": tr(t"vocabulary-search-field-door-width = Door width"),
    "door_height": tr(t"vocabulary-search-field-door-height = Door height"),
    "door_depth": tr(t"vocabulary-search-field-door-depth = Door depth"),
    "orientation": tr(t"vocabulary-search-field-orientation = Orientation"),
    "extender_length": tr(t"vocabulary-search-field-extender-length = Extender length"),
    "completion_at": RECORD_FACTS[RecordFact.COMPLETION_AT],
    "created_at": tr(t"vocabulary-search-field-created-at = Submitted"),
    "updated_at": tr(t"vocabulary-search-field-updated-at = Updated"),
    **TIMING_LABELS,
}

SEARCH_FIELD_DESCRIPTIONS: Mapping[str, Text] = {
    "title": tr(t"vocabulary-search-field-description-title = Words in the build or record title."),
    "name": tr(t"vocabulary-search-field-description-name = Words in the build's own name."),
    "subtitle": tr(t"vocabulary-search-field-description-subtitle = Words in the line shown under the title."),
    "description": tr(t"vocabulary-search-field-description-description = Words in the build's description."),
    "tag": tr(t"vocabulary-search-field-description-tag = A community tag on the build."),
    "restriction": tr(
        t"vocabulary-search-field-description-restriction = A component or design restriction the build follows."
    ),
    "type": tr(t"vocabulary-search-field-description-type = The build's type, such as flush or seamless."),
    "pattern": tr(t"vocabulary-search-field-description-pattern = The door's opening pattern."),
    "creator": tr(t"vocabulary-search-field-description-creator = A credited creator's name or public creator ID."),
    "version": tr(t"vocabulary-search-field-description-version = A Minecraft version the build works in."),
    "status": tr(t"vocabulary-search-field-description-status = The build's review status."),
    "kind": tr(t"vocabulary-search-field-description-kind = What the build is: a door, entrance, extender or utility."),
    "criterion": tr(
        t"vocabulary-search-field-description-criterion = What the record measures, such as fastest or smallest."
    ),
    "version_scope": tr(
        t"vocabulary-search-field-description-version-scope = Whether the record compares builds from every version or only those that work today."
    ),
    "record_version": tr(
        t"vocabulary-search-field-description-record-version = All time, a release ID, or an alias such as up_to_date."
    ),
    "record_state": tr(
        t"vocabulary-search-field-description-record-state = Whether a record is current or retired. Retired records only appear when asked for."
    ),
    "former_holder": tr(
        t"vocabulary-search-field-description-former-holder = The ID of a build that used to hold the record."
    ),
    "tied": tr(t"vocabulary-search-field-description-tied = The ID of a build that shares the record."),
    "volume": tr(t"vocabulary-search-field-description-volume = The number of blocks in the build's bounding box."),
    "width": tr(t"vocabulary-search-field-description-width = The build's width in blocks."),
    "height": tr(t"vocabulary-search-field-description-height = The build's height in blocks."),
    "depth": tr(t"vocabulary-search-field-description-depth = The build's depth in blocks."),
    "door_width": tr(t"vocabulary-search-field-description-door-width = The width of the doorway in blocks."),
    "door_height": tr(t"vocabulary-search-field-description-door-height = The height of the doorway in blocks."),
    "door_depth": tr(t"vocabulary-search-field-description-door-depth = The depth of the doorway in blocks."),
    "orientation": tr(
        t"vocabulary-search-field-description-orientation = How the door is placed, such as door, trapdoor or skydoor."
    ),
    "extender_length": tr(
        t"vocabulary-search-field-description-extender-length = How many blocks the extender reaches."
    ),
    "completion_at": tr(t"vocabulary-search-field-description-completion-at = When the creators finished the build."),
    "created_at": tr(t"vocabulary-search-field-description-created-at = When the build was submitted."),
    "updated_at": tr(t"vocabulary-search-field-description-updated-at = When the build was last changed."),
    "opening_time": tr(t"vocabulary-search-field-description-opening-time = Ticks from input until the door is open."),
    "visible_opening_time": tr(
        t"vocabulary-search-field-description-visible-opening-time = Ticks from input until the door looks open."
    ),
    "closing_time": tr(
        t"vocabulary-search-field-description-closing-time = Ticks from input until the door is closed."
    ),
    "visible_closing_time": tr(
        t"vocabulary-search-field-description-visible-closing-time = Ticks from input until the door looks closed."
    ),
    "opening_reset_time": tr(
        t"vocabulary-search-field-description-opening-reset-time = Ticks after opening until the door accepts input again."
    ),
    "closing_reset_time": tr(
        t"vocabulary-search-field-description-closing-reset-time = Ticks after closing until the door accepts input again."
    ),
    "extension_time": tr(
        t"vocabulary-search-field-description-extension-time = Ticks from input until the extender is extended."
    ),
    "retraction_time": tr(
        t"vocabulary-search-field-description-retraction-time = Ticks from input until the extender is retracted."
    ),
    "extension_reset_time": tr(
        t"vocabulary-search-field-description-extension-reset-time = Ticks after extending until the extender accepts input again."
    ),
    "retraction_reset_time": tr(
        t"vocabulary-search-field-description-retraction-reset-time = Ticks after retracting until the extender accepts input again."
    ),
}

# Contract groups keyed by the values the public API sends; build statuses travel as lowercase names.
VOCABULARY: Mapping[str, Mapping[str, Text]] = {
    "record_criterion": {criterion.value: label for criterion, label in RECORD_CRITERIA.items()},
    "build_kind": {kind.value: label for kind, label in BUILD_KINDS.items()},
    "version_scope": {scope.value: label for scope, label in VERSION_SCOPES.items()},
    "opening_shape": {shape.value: label for shape, label in OPENING_SHAPES.items()},
    "door_orientation": {str(key): label for key, label in DOOR_TYPES.items()},
    "extender_direction": {str(key): label for key, label in EXTENDER_DIRECTIONS.items()},
    "flight": {flight.value: label for flight, label in FLIGHTS.items()},
    "restriction_type": {str(key): label for key, label in RESTRICTION_TYPES.items()},
    "pattern_group": {group.value: label for group, label in PATTERN_GROUPS.items()},
    "record_fact": {fact.value: label for fact, label in RECORD_FACTS.items()},
    "build_status": {status.name.casefold(): label for status, label in BUILD_STATUSES.items()},
    "credit_role": {role.value: label for role, label in CREDIT_ROLES.items()},
    "submission_origin": {origin.value: label for origin, label in SUBMISSION_ORIGINS.items()},
    "schematic_license": {license.value: license.label for license in SchematicLicense},
    "record_state": RECORD_STATES,
    "search_field": SEARCH_FIELDS,
    "search_field_description": SEARCH_FIELD_DESCRIPTIONS,
    "decision_reason": {code: reason.title for code, reason in REASONS.items()},
    "decision_reason_guidance": {code: reason.guidance for code, reason in REASONS.items()},
}
