"""The authored build form, and dynamic option resolution for its catalogue fields.

One manifest describes every build field for both tasks that use it: submitting a new build and
editing a saved one. Each field says which tasks show it (`FormPurpose`), and a field can relax its
rules when editing (`EditRules`), because a saved build may hold values the submission rules no
longer allow. Callers never see the combined form: `build_submission_manifest` returns the submit
projection that drafts use and the HTTP API publishes, and `build_edit_manifest` returns the
projection the Discord build editor uses.

The server knows only the current revision. A change to the submit projection bumps
`CURRENT_SUBMISSION_SCHEMA_REVISION` and ships with a migration that moves every stored draft
and queued submission onto it, as `move_drafts_to_current_form` did. Edit-only fields and edit
rules do not appear in the submit projection, so adding them needs no new revision.
"""

from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache
from typing import Final

from squid.core.builds.domain.door_form import DoorFormKind
from squid.core.builds.domain.spec import MAX_REPORTED_VOLUME
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.form.fields import (
    CategoryForm,
    ChoiceOption,
    ControlKind,
    EditRules,
    FieldConstraints,
    FieldUnit,
    FormField,
    FormManifest,
    FormPurpose,
    FormSection,
    SubmissionOrigin,
    ValueKind,
    VisibilityOperator,
    VisibilityRule,
)
from squid.core.errors import JSONValue
from squid.core.i18n import localization_for, tr
from squid.core.schematics.domain.models import SchematicLicense
from squid_i18n import Localization, Text, localization_scope

DOOR_GEOMETRY_SECTION_ID: Final = "door_geometry"

SCHEMATIC_RIGHTS_FIELDS = frozenset({"schematic_visibility", "schematic_license", "rights_attestation"})
"""How a submission's schematic may be shared, asked only once the draft has one."""

LOCATION_FIELDS = frozenset({"server_ip", "coordinates", "command_to_get_to_build"})
"""How to reach a build on a server, which only people who may edit it directly see."""

CURRENT_SUBMISSION_PROTOCOL = 1
CURRENT_SUBMISSION_SCHEMA = "build_submission.v1"
CURRENT_SUBMISSION_SCHEMA_REVISION = 31
EDIT_SCHEMA = f"{CURRENT_SUBMISSION_SCHEMA}.edit"


class CheckedInFormManifestRegistry:
    """Resolve the current checked-in form."""

    async def current(self, *, locale: str | None) -> FormManifest:
        """Return the form new drafts use."""
        return build_submission_manifest(locale)

    async def get(
        self,
        schema_id: str,
        revision: int,
        *,
        locale: str | None,
    ) -> FormManifest | None:
        """Return the form a draft names, or None for any revision but the current one.

        A draft on another revision was written by a newer server during a deploy, since
        migrations move older drafts forward.
        """
        if revision != CURRENT_SUBMISSION_SCHEMA_REVISION:
            return None
        if schema_id == EDIT_SCHEMA:
            return build_edit_manifest(locale)
        if schema_id == CURRENT_SUBMISSION_SCHEMA:
            return build_submission_manifest(locale)
        return None

    async def edit(self, *, locale: str | None) -> FormManifest:
        """Return the current form for editing saved builds."""
        return build_edit_manifest(locale)


def build_submission_manifest(locale: str | None = None) -> FormManifest:
    """Build the submission form localized for one client."""
    return _localized_manifest(localization_for(locale), FormPurpose.SUBMIT)


def build_edit_manifest(locale: str | None = None) -> FormManifest:
    """Build the form for editing saved builds, localized for one client."""
    return _localized_manifest(localization_for(locale), FormPurpose.EDIT)


@lru_cache(maxsize=32)
def _localized_manifest(localization: Localization, purpose: FormPurpose) -> FormManifest:
    with localization_scope(localization):
        manifest = _build_form_manifest(purpose).for_purpose(purpose)
        if purpose is FormPurpose.EDIT:
            return replace(manifest, schema_id=EDIT_SCHEMA)
        return manifest


def _default_version_spec() -> JSONValue:
    return {"java": {}}


_SUBMIT_ONLY = frozenset({FormPurpose.SUBMIT})
_EDIT_ONLY = frozenset({FormPurpose.EDIT})


def _build_form_manifest(purpose: FormPurpose) -> FormManifest:
    # The manifest is JSON for web clients, so its text is resolved in the requested locale here.
    localize = Text.resolve
    display_name = FormField(
        id="display_name",
        label=localize(tr(t"submissions-application-forms-display-name = Build name")),
        help_text=localize(tr(t"submissions-name-shown = Shown next to the title generated from the build's details.")),
        control=ControlKind.TEXT,
        value_kind=ValueKind.STRING,
        constraints=FieldConstraints(max_length=120),
    )
    description = FormField(
        id="description",
        label=localize(tr(t"submissions-application-forms-description = Description")),
        control=ControlKind.TEXT,
        value_kind=ValueKind.STRING,
        constraints=FieldConstraints(max_length=4_000),
        edit_rules=EditRules(constraints=FieldConstraints(max_length=10_000)),
    )
    credits = FormField(
        id="credits",
        label=localize(tr(t"submissions-credits = Credits")),
        control=ControlKind.CREDITS,
        value_kind=ValueKind.CREDIT_LIST,
        required=True,
        constraints=FieldConstraints(min_length=1, max_length=120, min_items=1, max_items=20),
        required_capability="typed_credits",
        # Older saved builds can have no creators; requiring one would block every other edit.
        edit_rules=EditRules(required=False, constraints=FieldConstraints(min_length=1, max_length=120, max_items=100)),
    )
    build_size = (
        *(
            _integer_field(field_id, label, localize, required=False, maximum=512)
            for field_id, label in (
                ("capture_width", tr(t"submissions-application-forms-build-width = Build width")),
                ("capture_height", tr(t"submissions-application-forms-build-height = Build height")),
                ("capture_depth", tr(t"submissions-application-forms-build-depth = Build depth")),
            )
        ),
        _approximate_field(
            "dimensions_approximate",
            tr(t"submissions-dimensions-approximate = Dimensions are approximate"),
            localize,
            detail=True,
        ),
        # Builds imported from posts often state a volume but no schematic bounds.
        FormField(
            id="reported_volume",
            label=localize(tr(t"submissions-reported-volume = Volume")),
            control=ControlKind.NUMBER,
            value_kind=ValueKind.INTEGER,
            constraints=FieldConstraints(minimum=1, maximum=MAX_REPORTED_VOLUME),
            detail=True,
            approximate_field="reported_volume_approximate",
        ),
        _approximate_field(
            "reported_volume_approximate",
            tr(t"submissions-reported-volume-approximate = Volume is approximate"),
            localize,
            detail=True,
        ),
    )
    versions = (
        FormField(
            id="source_version",
            label=localize(tr(t"submissions-exact-source-minecraft = Minecraft version")),
            help_text=localize(
                tr(t"submissions-source-version-help = The version the schematic or world capture was exported from.")
            ),
            control=ControlKind.CHOICE,
            value_kind=ValueKind.STRING,
            required=True,
            option_source="approved_source_versions",
            constraints=FieldConstraints(min_length=1, max_length=80),
            # Only capture clients know the exported version.
            origins=frozenset(SubmissionOrigin) - {SubmissionOrigin.DISCORD, SubmissionOrigin.WEB},
            purposes=_SUBMIT_ONLY,
        ),
        FormField(
            id="version_spec",
            label=localize(tr(t"submissions-minecraft-compatibility = Minecraft version")),
            control=ControlKind.COMPATIBILITY,
            required_capability="release_claims",
            value_kind=ValueKind.COMPATIBILITY,
            option_source="approved_source_versions",
            required=True,
            default_factory=_default_version_spec,
        ),
        FormField(
            id="tested_server",
            label=localize(tr(t"submissions-tested-server = Tested on server")),
            control=ControlKind.CHOICE,
            value_kind=ValueKind.STRING,
            option_source="compatibility_servers",
            purposes=_SUBMIT_ONLY,
            detail=True,
        ),
    )
    tags = FormSection(
        id="tags",
        title=localize(tr(t"submissions-restrictions-tags = Restrictions and tags")),
        fields=(
            FormField(
                id="restrictions",
                label=localize(tr(t"submissions-application-forms-known-restrictions = Restrictions")),
                control=ControlKind.MULTI_CHOICE,
                value_kind=ValueKind.STRING_LIST,
                option_source="approved_restrictions",
                constraints=FieldConstraints(max_length=64, max_items=40),
                edit_rules=EditRules(constraints=FieldConstraints(max_length=64, max_items=400)),
                proposals_field="restriction_proposals",
            ),
            _proposal_field(
                "restriction_proposals",
                tr(t"submissions-propose-missing-restrictions = Other restrictions"),
                localize,
                max_items=5,
                helped=True,
                edits=True,
            ),
            *(
                # Imports keep the kind their post gave; a new submission proposes a plain
                # name and staff decide its kind.
                replace(
                    _proposal_field(field_id, label, localize, max_items=40),
                    origins=frozenset({SubmissionOrigin.DISCORD}),
                )
                for field_id, label in (
                    (
                        "wiring_restriction_proposals",
                        tr(t"submissions-propose-wiring-restrictions = Other wiring restrictions"),
                    ),
                    (
                        "animation_restriction_proposals",
                        tr(t"submissions-propose-animation-restrictions = Other animation restrictions"),
                    ),
                    (
                        "component_restriction_proposals",
                        tr(t"submissions-propose-component-restrictions = Other component restrictions"),
                    ),
                )
            ),
            FormField(
                id="community_tags",
                label=localize(tr(t"build-community-tags = Community tags")),
                control=ControlKind.MULTI_CHOICE,
                value_kind=ValueKind.STRING_LIST,
                option_source="community_tags",
                constraints=FieldConstraints(max_length=64, max_items=40),
            ),
            FormField(
                id="new_community_tags",
                label=localize(tr(t"build-new-community-tags = Create community tags")),
                control=ControlKind.NEW_COMMUNITY_TAGS,
                value_kind=ValueKind.COMMUNITY_TAG_LIST,
                constraints=FieldConstraints(max_items=5),
            ),
            FormField(
                id="measurements",
                label=localize(tr(t"build-measurements = Measurements")),
                control=ControlKind.SHOWCASE_TAGS,
                value_kind=ValueKind.SHOWCASE_TAG_LIST,
                option_source="measurements",
                required_capability="showcase_tag_values",
                constraints=FieldConstraints(max_items=40),
            ),
        ),
    )
    schematic_rights = (
        FormField(
            id="schematic_visibility",
            label=localize(tr(t"submissions-schematic-sharing = What people can do with the schematic")),
            help_text=localize(
                tr(
                    t"submissions-schematic-sharing-help = "
                    t"Viewing in 3D offers no download, but someone determined could still copy the file."
                )
            ),
            control=ControlKind.CHOICE,
            value_kind=ValueKind.STRING,
            required=True,
            purposes=_SUBMIT_ONLY,
            options=(
                ChoiceOption(
                    "reviewer_only",
                    localize(tr(t"submissions-schematic-reviewer-only = Only see a picture; staff get the file")),
                ),
                ChoiceOption(
                    "public_view",
                    localize(tr(t"submissions-schematic-public-view = View it in 3D, but not download it")),
                ),
                ChoiceOption(
                    "public_download", localize(tr(t"submissions-schematic-public-download = View and download it"))
                ),
            ),
        ),
        FormField(
            id="schematic_license",
            label=localize(tr(t"submissions-public-schematic-license = Schematic license")),
            help_text=localize(
                tr(
                    t"submissions-schematic-license-help = All rights reserved: "
                    t"people can view and download it here, but not share or change it."
                )
            ),
            control=ControlKind.CHOICE,
            value_kind=ValueKind.STRING,
            required=True,
            options=tuple(ChoiceOption(license.value, localize(license.choice_label)) for license in SchematicLicense),
            visible_when=VisibilityRule("schematic_visibility", VisibilityOperator.EQUALS, "public_download"),
            purposes=_SUBMIT_ONLY,
        ),
        FormField(
            id="rights_attestation",
            label=localize(
                tr(
                    t"submissions-i-permission-publish = I "
                    t"have permission to publish this schematic here on these terms."
                )
            ),
            control=ControlKind.BOOLEAN,
            value_kind=ValueKind.BOOLEAN,
            required=True,
            constraints=FieldConstraints(must_equal=True),
            visible_when=VisibilityRule(
                "schematic_visibility", VisibilityOperator.IN, ["public_view", "public_download"]
            ),
            purposes=_SUBMIT_ONLY,
        ),
    )
    completion = (
        FormField(
            id="completion_date",
            label=localize(tr(t"submissions-completion-date-context = Completion date")),
            help_text=localize(
                tr(t"submissions-completion-date-help = A year, month or day, such as 2019, 2019-03 or 2019-03-14.")
            ),
            control=ControlKind.TEXT,
            value_kind=ValueKind.PARTIAL_DATE,
        ),
        FormField(
            id="completion_evidence",
            label=localize(tr(t"submissions-completion-evidence = Completion evidence")),
            help_text=localize(
                tr(t"submissions-completion-evidence-help = Such as the video or message it was first shown in.")
            ),
            control=ControlKind.TEXT,
            value_kind=ValueKind.STRING,
            constraints=FieldConstraints(max_length=200),
        ),
        # Some saved builds have free text instead of a date. Edits show it until someone
        # gives the date, which replaces it.
        FormField(
            id="completion",
            label=localize(tr(t"submissions-completion-note = Earlier note on when it was finished")),
            help_text=localize(tr(t"submissions-completion-note-help = Giving the date above replaces this note.")),
            control=ControlKind.TEXT,
            value_kind=ValueKind.STRING,
            constraints=FieldConstraints(max_length=100),
            purposes=_EDIT_ONLY,
        ),
    )
    # Submissions name their earlier version by starting from it, so only edits ask.
    iteration = (
        FormField(
            id="earlier_version",
            label=localize(tr(t"submissions-earlier-version = Earlier version")),
            help_text=localize(
                tr(t"submissions-earlier-version-help = The published build this one improves on, if any.")
            ),
            control=ControlKind.BUILD,
            value_kind=ValueKind.INTEGER,
            constraints=FieldConstraints(minimum=1),
            required_capability="build",
            purposes=_EDIT_ONLY,
        ),
        FormField(
            id="iteration_note",
            label=localize(tr(t"submissions-iteration-note = What changed since then")),
            control=ControlKind.TEXT,
            value_kind=ValueKind.STRING,
            constraints=FieldConstraints(max_length=500),
            visible_when=VisibilityRule("earlier_version", VisibilityOperator.NOT_EQUALS, None),
            purposes=_EDIT_ONLY,
        ),
    )
    disclosures = (
        FormField(
            id="sponsor_attribution",
            label=localize(
                tr(t"submissions-credit-minecraft-server = Credit the Minecraft server this submission came from")
            ),
            control=ControlKind.BOOLEAN,
            value_kind=ValueKind.BOOLEAN,
            default_factory=bool,
            origins=frozenset({SubmissionOrigin.PAPER}),
            purposes=_SUBMIT_ONLY,
        ),
    )
    verification = (
        FormField(
            id="record_eligible",
            label=localize(tr(t"build-edit-record-eligible = Eligible for records")),
            help_text=localize(
                tr(
                    t"build-edit-record-eligible-help = Clear this for joke builds. Staff review changes to eligibility."
                )
            ),
            control=ControlKind.BOOLEAN,
            value_kind=ValueKind.BOOLEAN,
            purposes=_EDIT_ONLY,
        ),
        FormField(
            id="details_verified",
            label=localize(tr(t"build-edit-verify-details = I've verified all the build details")),
            help_text=localize(
                tr(t"build-edit-verify-details-help = Once this edit is applied, 🤖 will disappear from the title.")
            ),
            control=ControlKind.BOOLEAN,
            value_kind=ValueKind.BOOLEAN,
            visible_when=VisibilityRule("details_verified", VisibilityOperator.NOT_EQUALS, None),
            purposes=_EDIT_ONLY,
        ),
    )
    # The build itself comes first and the paperwork last; each category places these
    # around its own sections with `section_order`.
    common = (
        FormSection(
            id="identity",
            title=localize(tr(t"submissions-name-and-credits = Name and credits")),
            fields=(display_name, description, credits, *completion, *iteration, *verification),
        ),
        FormSection(
            id="build_size",
            title=localize(tr(t"submissions-overall-size = Overall size")),
            fields=build_size,
        ),
        FormSection(
            id="versions",
            title=localize(tr(t"submissions-versions = Minecraft version")),
            fields=versions,
        ),
        tags,
        _links_and_location(localize),
        FormSection(
            id="publishing",
            title=localize(tr(t"submissions-before-submitting = Before you submit")),
            fields=(*schematic_rights, *disclosures),
        ),
    )
    patterns = _pattern_section(localize)
    return FormManifest(
        schema_id=CURRENT_SUBMISSION_SCHEMA,
        revision=CURRENT_SUBMISSION_SCHEMA_REVISION,
        minimum_protocol=CURRENT_SUBMISSION_PROTOCOL,
        maximum_protocol=CURRENT_SUBMISSION_PROTOCOL,
        common_sections=common,
        categories=(
            _door_form(localize),
            _extender_form(localize),
            CategoryForm(
                "utility",
                localize(tr(t"submissions-application-forms-utility = Utility")),
                (patterns,),
                ("build_size", *_SECTIONS_AFTER_BUILD),
            ),
            CategoryForm(
                "flying_machine",
                localize(tr(t"submissions-application-forms-flying-machine = Flying machine")),
                (
                    FormSection(
                        id="flight",
                        title=localize(tr(t"submissions-flight = Movement")),
                        fields=(
                            FormField(
                                id="movement_modes",
                                label=localize(tr(t"submissions-movement-modes = Movements")),
                                help_text=localize(
                                    tr(
                                        t"submissions-movement-modes-help = Every way the machine can keep moving. "
                                        t"Attach a schematic, which every flying machine needs, and Squid fills "
                                        t"this in if it can fly it."
                                    )
                                ),
                                control=ControlKind.MOVEMENT_MODES,
                                value_kind=ValueKind.MOVEMENT_MODE_LIST,
                                constraints=FieldConstraints(max_items=100),
                                required_capability="movement_modes",
                            ),
                        ),
                    ),
                    patterns,
                ),
                ("flight", "build_size", *_SECTIONS_AFTER_BUILD),
            ),
            CategoryForm(
                "entrance",
                localize(tr(t"submissions-application-forms-entrance = Entrance")),
                (
                    FormSection(
                        id="entrance_opening",
                        title=localize(tr(t"entrance-opening = Entrance opening")),
                        fields=_opening_fields(localize),
                    ),
                    patterns,
                    _entrance_timing_section(localize),
                ),
                ("entrance_opening", "build_size", "door_timing", *_SECTIONS_AFTER_BUILD),
            ),
            CategoryForm(
                "other",
                localize(tr(t"submissions-application-forms-other = Other")),
                (patterns,),
                ("build_size", *_SECTIONS_AFTER_BUILD),
            ),
        ),
    )


# The order after a category's own measurements: versions, classification, then who made the
# build and the one-off submission questions.
_SECTIONS_AFTER_BUILD = ("versions", "patterns", "tags", "identity", "links_location", "publishing")


def _opening_fields(localize: Callable[[Text], str], *, door: bool = False) -> tuple[FormField, ...]:
    return (
        _integer_field(
            "opening_width",
            tr(t"submissions-door-width = Door width")
            if door
            else tr(t"submissions-clear-opening-width = Entrance width"),
            localize,
            required=True,
            maximum=512,
        ),
        _integer_field(
            "opening_height",
            tr(t"submissions-door-height = Door height")
            if door
            else tr(t"submissions-clear-opening-height = Entrance height"),
            localize,
            required=True,
            maximum=512,
        ),
        _integer_field(
            "opening_depth",
            tr(t"submissions-door-depth = Door depth")
            if door
            else tr(t"submissions-clear-opening-depth = Entrance depth"),
            localize,
            required=False,
            maximum=512,
        ),
    )


def _door_form(localize: Callable[[Text], str]) -> CategoryForm:
    # The door type decides how the opening is read: width by height is ordered only for doors.
    door_type = FormField(
        id="door_orientation",
        label=localize(tr(t"submissions-application-forms-door-orientation = Door type")),
        control=ControlKind.CHOICE,
        value_kind=ValueKind.STRING,
        required=True,
        default_factory=lambda: "door",
        options=(
            ChoiceOption("door", localize(tr(t"submissions-application-forms-door = Door"))),
            ChoiceOption("skydoor", localize(tr(t"submissions-application-forms-skydoor = Skydoor"))),
            ChoiceOption("trapdoor", localize(tr(t"submissions-application-forms-trapdoor = Trapdoor"))),
        ),
    )
    form = FormField(
        id="door_form",
        label=localize(tr(t"submissions-door-form = Sizes")),
        help_text=localize(
            tr(
                t"submissions-door-form-help = "
                t"An expandable door gets bigger by adding layers. "
                t"A tileable door is separate copies side by side, each with its own input."
            )
        ),
        control=ControlKind.CHOICE,
        value_kind=ValueKind.STRING,
        options=(
            ChoiceOption(DoorFormKind.FIXED, localize(tr(t"submissions-door-form-fixed = One size"))),
            ChoiceOption(DoorFormKind.EXPANDABLE, localize(tr(t"submissions-door-form-expandable = Expandable"))),
            ChoiceOption(DoorFormKind.TILEABLE, localize(tr(t"submissions-door-form-tileable = Tileable"))),
        ),
    )
    expansion = FormField(
        id="door_expansion",
        label=localize(tr(t"submissions-door-expansion = Other sizes")),
        help_text=localize(
            tr(
                t"submissions-door-expansion-help = "
                t"For a design that can be built wider, taller or deeper than your schematic."
            )
        ),
        control=ControlKind.DOOR_EXPANSION,
        value_kind=ValueKind.DOOR_EXPANSION,
        required_capability="door_expansion",
        visible_when=VisibilityRule("door_form", VisibilityOperator.EQUALS, DoorFormKind.EXPANDABLE.value),
    )
    return CategoryForm(
        code="door",
        label=localize(tr(t"submissions-application-forms-door = Door")),
        sections=(
            FormSection(
                id=DOOR_GEOMETRY_SECTION_ID,
                title=localize(tr(t"submissions-door-type-opening = Door type and size")),
                fields=(door_type, *_opening_fields(localize, door=True), form, expansion),
            ),
            FormSection(
                id="door_tile",
                title=localize(tr(t"submissions-door-tile = One tile")),
                fields=_tile_fields(localize),
            ),
            _pattern_section(localize),
            _entrance_timing_section(localize),
        ),
        section_order=(DOOR_GEOMETRY_SECTION_ID, "door_tile", "build_size", "door_timing", *_SECTIONS_AFTER_BUILD),
    )


def _tile_fields(localize: Callable[[Text], str]) -> tuple[FormField, ...]:
    """One tile's opening, outer size and speed. The other door fields describe the door in the schematic."""
    fields = (
        *(
            _integer_field(field_id, label, localize, required=False, maximum=512)
            for field_id, label in (
                ("tile_opening_width", tr(t"submissions-tile-opening-width = Door width of one tile")),
                ("tile_opening_height", tr(t"submissions-tile-opening-height = Door height of one tile")),
                ("tile_opening_depth", tr(t"submissions-tile-opening-depth = Door depth of one tile")),
                ("tile_width", tr(t"submissions-tile-width = Build width of one tile")),
                ("tile_height", tr(t"submissions-tile-height = Build height of one tile")),
                ("tile_depth", tr(t"submissions-tile-depth = Build depth of one tile")),
            )
        ),
        FormField(
            id="tile_volume",
            label=localize(tr(t"submissions-tile-volume = Volume of one tile")),
            help_text=localize(tr(t"submissions-tile-volume-help = Only if it isn't width times height times depth.")),
            control=ControlKind.NUMBER,
            value_kind=ValueKind.INTEGER,
            constraints=FieldConstraints(minimum=1, maximum=MAX_REPORTED_VOLUME),
        ),
        _duration_field("tile_opening_time", tr(t"submissions-tile-opening-time = Opening time of one tile"), localize),
        _duration_field("tile_closing_time", tr(t"submissions-tile-closing-time = Closing time of one tile"), localize),
    )
    tileable = VisibilityRule("door_form", VisibilityOperator.EQUALS, DoorFormKind.TILEABLE.value)
    return tuple(replace(field, visible_when=tileable) for field in fields)


def _entrance_timing_section(localize: Callable[[Text], str]) -> FormSection:
    return FormSection(
        id="door_timing",
        title=localize(tr(t"submissions-optional-default-timing = Timings")),
        fields=(
            *_door_timing_fields(localize),
            FormField(
                id="timing_convention",
                label=localize(tr(t"submissions-timing-convention = Timing convention")),
                control=ControlKind.CHOICE,
                value_kind=ValueKind.STRING,
                detail=True,
                options=(
                    ChoiceOption(TimingConvention.OLDEST, localize(tr(t"submissions-timing-oldest = Oldest terms"))),
                    ChoiceOption(TimingConvention.MID, localize(tr(t"submissions-timing-mid = New or mid terms"))),
                    ChoiceOption(TimingConvention.NEWEST, localize(tr(t"submissions-timing-newest = Newest terms"))),
                ),
            ),
        ),
    )


def _door_timing_fields(localize: Callable[[Text], str]) -> tuple[FormField, ...]:
    # Ordering by direction keeps each motion together.
    timings = (
        (
            _duration_field("opening_time", tr(t"submissions-application-forms-opening-time = Opening time"), localize),
            tr(t"submissions-opening-time-approximate = Opening time is approximate"),
        ),
        (
            _duration_field(
                "visible_opening_time", tr(t"submissions-visible-opening-time = Visible opening time"), localize
            ),
            tr(t"submissions-visible-opening-time-approximate = Visible opening time is approximate"),
        ),
        (
            _duration_field("opening_reset_time", tr(t"submissions-opening-reset-time = Opening reset time"), localize),
            tr(t"submissions-opening-reset-time-approximate = Opening reset time is approximate"),
        ),
        (
            _duration_field("closing_time", tr(t"submissions-application-forms-closing-time = Closing time"), localize),
            tr(t"submissions-closing-time-approximate = Closing time is approximate"),
        ),
        (
            _duration_field(
                "visible_closing_time", tr(t"submissions-visible-closing-time = Visible closing time"), localize
            ),
            tr(t"submissions-visible-closing-time-approximate = Visible closing time is approximate"),
        ),
        (
            _duration_field("closing_reset_time", tr(t"submissions-closing-reset-time = Closing reset time"), localize),
            tr(t"submissions-closing-reset-time-approximate = Closing reset time is approximate"),
        ),
    )
    return _timing_fields(timings, localize)


def _timing_fields(
    timings: tuple[tuple[FormField, Text], ...], localize: Callable[[Text], str]
) -> tuple[FormField, ...]:
    return tuple(
        field
        for timing, label in timings
        for field in (
            replace(
                timing,
                detail=timing.id.startswith("visible_") or timing.id.endswith("_reset_time"),
                approximate_field=f"{timing.id}_approximate",
            ),
            _approximate_field(f"{timing.id}_approximate", label, localize, detail=True),
        )
    )


def _approximate_field(
    field_id: str, label: Text, localize: Callable[[Text], str], *, detail: bool = False
) -> FormField:
    return FormField(
        id=field_id,
        label=localize(label),
        control=ControlKind.BOOLEAN,
        value_kind=ValueKind.BOOLEAN,
        detail=detail,
    )


def _extender_form(localize: Callable[[Text], str]) -> CategoryForm:
    return CategoryForm(
        code="extender",
        label=localize(tr(t"submissions-application-forms-extender = Extender")),
        sections=(
            FormSection(
                id="extender_geometry",
                title=localize(tr(t"submissions-application-forms-extender-movement = Extender size and direction")),
                fields=(
                    FormField(
                        id="movement_orientation",
                        label=localize(tr(t"submissions-application-forms-movement-orientation = Direction")),
                        control=ControlKind.CHOICE,
                        value_kind=ValueKind.STRING,
                        required=True,
                        edit_rules=EditRules(required=False),
                        options=(
                            ChoiceOption(
                                "horizontal", localize(tr(t"submissions-application-forms-horizontal = Horizontal"))
                            ),
                            ChoiceOption(
                                "vertical_up",
                                localize(tr(t"submissions-application-forms-vertical-upward = Vertical upward")),
                            ),
                            ChoiceOption(
                                "vertical_down",
                                localize(tr(t"submissions-application-forms-vertical-downward = Vertical downward")),
                            ),
                        ),
                    ),
                    _integer_field(
                        "extension_length",
                        tr(t"submissions-application-forms-extension-length = Extension length"),
                        localize,
                        required=True,
                        maximum=512,
                    ),
                ),
            ),
            _pattern_section(localize),
            FormSection(
                id="extender_timing",
                title=localize(tr(t"submissions-optional-default-timing = Timings")),
                fields=_timing_fields(
                    (
                        (
                            _duration_field(
                                "extension_time",
                                tr(t"submissions-application-forms-extension-time = Extension time"),
                                localize,
                            ),
                            tr(t"submissions-extension-time-approximate = Extension time is approximate"),
                        ),
                        (
                            _duration_field(
                                "retraction_time",
                                tr(t"submissions-application-forms-retraction-time = Retraction time"),
                                localize,
                            ),
                            tr(t"submissions-retraction-time-approximate = Retraction time is approximate"),
                        ),
                        (
                            _duration_field(
                                "extension_reset_time",
                                tr(t"vocabulary-record-fact-extension-reset = Extension reset time"),
                                localize,
                            ),
                            tr(t"submissions-extension-reset-time-approximate = Extension reset time is approximate"),
                        ),
                        (
                            _duration_field(
                                "retraction_reset_time",
                                tr(t"vocabulary-record-fact-retraction-reset = Retraction reset time"),
                                localize,
                            ),
                            tr(t"submissions-retraction-reset-time-approximate = Retraction reset time is approximate"),
                        ),
                    ),
                    localize,
                ),
            ),
        ),
        section_order=("extender_geometry", "build_size", "extender_timing", *_SECTIONS_AFTER_BUILD),
    )


def _links_and_location(localize: Callable[[Text], str]) -> FormSection:
    """External references for submissions, and location details for saved-build editing."""

    def text(field_id: str, label: Text, max_length: int) -> FormField:
        return FormField(
            id=field_id,
            label=localize(label),
            control=ControlKind.TEXT,
            value_kind=ValueKind.STRING,
            constraints=FieldConstraints(max_length=max_length),
            purposes=_EDIT_ONLY,
        )

    return FormSection(
        id="links_location",
        title=localize(tr(t"submissions-external-links = External links")),
        edit_title=localize(tr(t"build-edit-form-links-location = Links and location")),
        fields=(
            FormField(
                id="links",
                label=localize(tr(t"submissions-links = Links")),
                help_text=localize(
                    tr(t"submissions-links-help = Videos, pictures and world downloads hosted elsewhere.")
                ),
                control=ControlKind.LINKS,
                value_kind=ValueKind.LINK_LIST,
                constraints=FieldConstraints(max_items=100),
                required_capability="link_list",
            ),
            text("server_ip", tr(t"build-edit-form-server = Server address"), 500),
            text("coordinates", tr(t"build-edit-form-coordinates = Coordinates"), 500),
            text("command_to_get_to_build", tr(t"build-edit-form-command = Command to get there"), 2_000),
        ),
    )


def _pattern_section(localize: Callable[[Text], str]) -> FormSection:
    return FormSection(
        id="patterns",
        title=localize(tr(t"submissions-application-forms-mechanism-patterns = Patterns")),
        fields=(
            FormField(
                id="patterns",
                label=localize(tr(t"submissions-application-forms-known-patterns = Patterns")),
                control=ControlKind.MULTI_CHOICE,
                value_kind=ValueKind.STRING_LIST,
                option_source="approved_patterns",
                constraints=FieldConstraints(max_length=64, max_items=20),
                edit_rules=EditRules(constraints=FieldConstraints(max_length=64, max_items=50)),
                proposals_field="pattern_proposals",
            ),
            _proposal_field(
                "pattern_proposals",
                tr(t"submissions-propose-missing-patterns = Other patterns"),
                localize,
                max_items=5,
                helped=True,
                edits=True,
            ),
        ),
    )


def _proposal_field(
    field_id: str,
    label: Text,
    localize: Callable[[Text], str],
    *,
    max_items: int,
    helped: bool = False,
    edits: bool = False,
) -> FormField:
    """A one-per-line list of names missing from a catalogue, which staff review.

    With `edits`, an edit lists the build's unofficial names here; a saved build may hold more.
    """
    return FormField(
        id=field_id,
        label=localize(label),
        help_text=localize(
            tr(
                t"submissions-suggestions-unofficial = Not in the list? Add them here, one per line. Staff review new ones."
            )
        )
        if helped
        else None,
        control=ControlKind.TEXT,
        value_kind=ValueKind.STRING_LIST,
        repeatable=True,
        constraints=FieldConstraints(max_length=200, max_items=max_items),
        required_capability="repeatable_text",
        edit_rules=EditRules(constraints=FieldConstraints(max_length=200, max_items=400)) if edits else None,
        purposes=frozenset({FormPurpose.SUBMIT, FormPurpose.EDIT}) if edits else _SUBMIT_ONLY,
    )


def _integer_field(
    field_id: str,
    label: Text,
    localize: Callable[[Text], str],
    *,
    required: bool,
    maximum: int,
) -> FormField:
    return FormField(
        id=field_id,
        label=localize(label),
        control=ControlKind.NUMBER,
        value_kind=ValueKind.INTEGER,
        unit=FieldUnit.BLOCKS,
        required=required,
        edit_rules=EditRules(required=False) if required else None,
        constraints=FieldConstraints(minimum=1, maximum=maximum),
    )


def _duration_field(field_id: str, label: Text, localize: Callable[[Text], str]) -> FormField:
    return FormField(
        id=field_id,
        label=localize(label),
        help_text=localize(tr(t"submissions-enter-game-ticks = Include a unit: 30gt, 15rt, or 1.5s.")),
        control=ControlKind.DURATION,
        value_kind=ValueKind.GAME_TICKS,
        unit=FieldUnit.GAME_TICKS,
        constraints=FieldConstraints(minimum=None if field_id.endswith("_reset_time") else 0),
    )
