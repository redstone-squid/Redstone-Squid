"""The authored build form, and dynamic option resolution for its catalogue fields.

One manifest describes every build field for both tasks that use it: submitting a new build and
editing a saved one. Each field says which tasks show it (`FormPurpose`), and a field can relax its
rules when editing (`EditRules`), because a saved build may hold values the submission rules no
longer allow. Callers never see the combined form: `build_submission_manifest` returns the submit
projection that drafts pin and the HTTP API publishes, and `build_edit_manifest` returns the
projection the Discord build editor uses.

Checked-in revisions are immutable for submissions. Edit-only fields and edit rules do not
appear in the submit projection, so adding them does not change a pinned revision.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from functools import lru_cache
from typing import Final

from squid.core.builds.domain import MediaLink
from squid.core.builds.domain.spec import MAX_REPORTED_VOLUME
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.form.fields import (
    CategoryForm,
    ChoiceOption,
    ControlKind,
    EditRules,
    FieldConstraints,
    FieldRule,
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
from squid.core.errors import InvalidStateError, JSONValue
from squid.core.i18n import localization_for, tr
from squid.core.validation import FieldErrorCode
from squid_i18n import Localization, Text, localization_scope

DOOR_GEOMETRY_SECTION_ID: Final = "door_geometry"

LOCATION_FIELDS = frozenset({"server_ip", "coordinates", "command_to_get_to_build"})
"""How to reach a build on a server, which only people who may edit it directly see."""

CURRENT_SUBMISSION_PROTOCOL = 1
CURRENT_SUBMISSION_SCHEMA = "build_submission.v1"
# Older revisions remain immutable for pinned drafts and queued submissions.
COMPATIBILITY_ATTESTATION_REVISION = 11
SECTION_ORDER_REVISION = 12
IMPORT_PROVENANCE_REVISION = 13
RESET_TIMES_REVISION = 14
MEASUREMENT_PRECISION_REVISION = 15
GROUPED_CONTROLS_REVISION = 16
EXTENDER_RESET_TIMES_REVISION = 17
TIMING_CONVENTION_REVISION = 18
RELEASE_CLAIMS_REVISION = 19
DOOR_EXPANSION_REVISION = 20
UNOFFICIAL_TAG_EDIT_REVISION = 21
"""Edits list a build's unofficial tag names in the "Other …" fields, from this revision."""
COMPLETION_DATE_REVISION = 22
"""The completion date is a year, month or day with a note on how it is known, from this revision."""
ITERATION_LINK_REVISION = 23
"""Edits name the build's earlier version and what changed since, from this revision."""
ENTRANCE_OPENING_REVISION = 24
COMMUNITY_TAGS_REVISION = 25
CURRENT_SUBMISSION_SCHEMA_REVISION = COMMUNITY_TAGS_REVISION
_CHECKED_IN_REVISIONS = frozenset(range(2, CURRENT_SUBMISSION_SCHEMA_REVISION + 1))


class CheckedInFormManifestRegistry:
    """Resolve the current checked-in schema and reject revisions this binary cannot serve."""

    async def current(self, *, locale: str | None) -> FormManifest:
        """Return the revision selected for newly created drafts."""
        return build_submission_manifest(locale)

    async def get(
        self,
        schema_id: str,
        revision: int,
        *,
        locale: str | None,
    ) -> FormManifest | None:
        """Return a pinned schema when its exact immutable revision is still available."""
        if schema_id == f"{CURRENT_SUBMISSION_SCHEMA}.edit" and revision in _CHECKED_IN_REVISIONS:
            return build_edit_manifest(locale, revision=revision)
        if schema_id != CURRENT_SUBMISSION_SCHEMA or revision not in _CHECKED_IN_REVISIONS:
            return None
        return build_submission_manifest(locale, revision=revision)

    async def edit(self, *, locale: str | None) -> FormManifest:
        """Return the current form for editing saved builds."""
        return build_edit_manifest(locale)


def build_submission_manifest(
    locale: str | None = None,
    *,
    revision: int = CURRENT_SUBMISSION_SCHEMA_REVISION,
) -> FormManifest:
    """Build the checked-in schema revision localized for one client."""
    if revision not in _CHECKED_IN_REVISIONS:
        msg = tr(t"submissions-unsupported-checked-submission = unsupported checked-in submission form revision")
        raise InvalidStateError(msg)
    return _localized_manifest(localization_for(locale), revision, FormPurpose.SUBMIT)


def build_edit_manifest(
    locale: str | None = None, *, revision: int = CURRENT_SUBMISSION_SCHEMA_REVISION
) -> FormManifest:
    """Build the current form for editing saved builds, localized for one client."""
    return _localized_manifest(localization_for(locale), revision, FormPurpose.EDIT)


@lru_cache(maxsize=32)
def _localized_manifest(localization: Localization, revision: int, purpose: FormPurpose) -> FormManifest:
    with localization_scope(localization):
        manifest = _build_form_manifest(revision, purpose=purpose).for_purpose(purpose)
        if purpose is FormPurpose.EDIT:
            return replace(manifest, schema_id=f"{CURRENT_SUBMISSION_SCHEMA}.edit")
        return manifest


def _default_compatibility() -> JSONValue:
    return {"editions": [{"edition": "Java", "claims": []}]}


_SUBMIT_ONLY = frozenset({FormPurpose.SUBMIT})
_EDIT_ONLY = frozenset({FormPurpose.EDIT})


def _build_form_manifest(revision: int, *, purpose: FormPurpose) -> FormManifest:
    # The manifest is JSON for web clients, so its text is resolved in the requested locale here.
    localize = Text.resolve
    grouped = revision >= GROUPED_CONTROLS_REVISION
    sponsor_label = (
        tr(t"submissions-show-sponsoring-server = Show the sponsoring server on this build")
        if revision == 2
        else tr(t"submissions-credit-minecraft-server = Credit the Minecraft server this submission came from")
    )
    display_name = FormField(
        id="display_name",
        label=localize(tr(t"submissions-application-forms-display-name = Build name")),
        help_text=localize(
            tr(t"submissions-name-shown = Shown next to the title generated from the build's details.")
            if grouped
            else tr(
                t"submissions-optional-name-shown = Optional. Shown next to the title generated from the build's details."
            )
        ),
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
        id="credits" if revision >= 5 else "creators",
        label=localize(tr(t"submissions-credits = Credits"))
        if revision >= 5
        else localize(tr(t"submissions-application-forms-creators = Creators")),
        control=ControlKind.CREDITS if revision >= 5 else ControlKind.TEXT,
        value_kind=ValueKind.CREDIT_LIST if revision >= 5 else ValueKind.STRING_LIST,
        required=True,
        repeatable=revision < 5,
        constraints=FieldConstraints(min_length=1, max_length=120, min_items=1, max_items=20),
        required_capability="typed_credits" if revision >= 5 else "repeatable_text",
        # Older saved builds can have no creators; requiring one would block every other edit.
        edit_rules=EditRules(required=False, constraints=FieldConstraints(min_length=1, max_length=120, max_items=100)),
    )
    build_size = tuple(
        _integer_field(field_id, label, localize, required=revision < 4, maximum=512)
        for field_id, label in (
            ("capture_width", tr(t"submissions-application-forms-build-width = Build width")),
            ("capture_height", tr(t"submissions-application-forms-build-height = Build height")),
            ("capture_depth", tr(t"submissions-application-forms-build-depth = Build depth")),
        )
    )
    if revision >= MEASUREMENT_PRECISION_REVISION:
        build_size += (
            _approximate_field(
                "dimensions_approximate",
                tr(t"submissions-dimensions-approximate = Dimensions are approximate"),
                localize,
                detail=grouped,
            ),
            # Builds imported from posts often state a volume but no schematic bounds.
            FormField(
                id="reported_volume",
                label=localize(tr(t"submissions-reported-volume = Reported volume")),
                help_text=localize(
                    tr(t"submissions-reported-volume-help = Enclosing volume in cubic blocks, if the author gave one.")
                ),
                control=ControlKind.NUMBER,
                value_kind=ValueKind.INTEGER,
                constraints=FieldConstraints(minimum=1, maximum=MAX_REPORTED_VOLUME),
                detail=grouped,
                approximate_field="reported_volume_approximate" if grouped else None,
            ),
            _approximate_field(
                "reported_volume_approximate",
                tr(t"submissions-reported-volume-approximate = Reported volume is approximate"),
                localize,
                detail=grouped,
            ),
        )
    versions = (
        FormField(
            id="source_version",
            label=localize(tr(t"submissions-exact-source-minecraft = Minecraft version")),
            help_text=(
                localize(
                    tr(
                        t"submissions-source-version-help = "
                        t"The version the schematic or world capture was exported from."
                    )
                )
                if revision >= 4
                else None
            ),
            control=ControlKind.CHOICE,
            value_kind=ValueKind.STRING,
            required=True,
            option_source="approved_source_versions",
            constraints=FieldConstraints(min_length=1, max_length=80),
            # Only capture clients know the exported version. Web submitters answer "Works in",
            # which their schematic's version prefills.
            origins=(
                frozenset(SubmissionOrigin) - {SubmissionOrigin.DISCORD, SubmissionOrigin.WEB}
                if grouped
                else frozenset(SubmissionOrigin) - {SubmissionOrigin.DISCORD}
                if revision >= 4
                else frozenset(SubmissionOrigin)
            ),
            purposes=_SUBMIT_ONLY,
        ),
        # A saved build lists every version it was recorded for, not the one it was exported from.
        FormField(
            id="versions",
            label=localize(tr(t"build-edit-form-versions = Minecraft versions")),
            control=ControlKind.MULTI_CHOICE,
            value_kind=ValueKind.STRING_LIST,
            option_source="approved_source_versions",
            constraints=FieldConstraints(max_length=80, max_items=100),
            purposes=_EDIT_ONLY,
        ),
        FormField(
            id="version_compatibility",
            label=localize(
                tr(t"submissions-works-in = Works in")
                if grouped
                else tr(t"submissions-compatibility-attestation = Confirm the build works in")
            ),
            help_text=localize(
                tr(t"submissions-works-in-help = A release you tested it in, or a server it runs on.")
                if grouped
                else tr(
                    t"submissions-compatibility-attestation-help = Choose a release or a server you know the build works on."
                )
            ),
            control=ControlKind.CHOICE,
            value_kind=ValueKind.STRING,
            required=True,
            option_source="build_compatibility_versions",
            constraints=FieldConstraints(min_length=1, max_length=100),
        )
        if revision >= COMPATIBILITY_ATTESTATION_REVISION and purpose is FormPurpose.SUBMIT
        else FormField(
            id="version_compatibility",
            label=localize(tr(t"submissions-declared-version-compatibility = Works in versions")),
            control=ControlKind.TEXT,
            value_kind=ValueKind.STRING,
            constraints=FieldConstraints(max_length=500),
        ),
    )
    if revision >= RELEASE_CLAIMS_REVISION:
        versions = (
            versions[0],
            FormField(
                id="compatibility",
                label=localize(tr(t"submissions-minecraft-compatibility = Minecraft compatibility")),
                control=ControlKind.COMPATIBILITY,
                required_capability="release_claims",
                value_kind=ValueKind.COMPATIBILITY,
                option_source="approved_source_versions",
                required=True,
                default_factory=_default_compatibility,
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
        id="tags" if revision >= 10 else "taxonomy",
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
                proposals_field="restriction_proposals" if grouped else None,
            ),
            _proposal_field(
                "restriction_proposals",
                tr(t"submissions-propose-missing-restrictions = Other restrictions"),
                localize,
                max_items=5,
                helped=True,
                edits=revision >= UNOFFICIAL_TAG_EDIT_REVISION,
            ),
            *(
                tuple(
                    # Imports keep the kind their post gave; a new submission proposes a plain
                    # name and staff decide its kind.
                    replace(
                        _proposal_field(field_id, label, localize, max_items=40),
                        origins=frozenset({SubmissionOrigin.DISCORD}) if grouped else frozenset(SubmissionOrigin),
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
                )
                if revision >= 7
                else ()
            ),
            *(
                (
                    FormField(
                        id="community_tags",
                        label=localize(tr(t"build-community-tags = Community tags")),
                        control=ControlKind.MULTI_CHOICE,
                        value_kind=ValueKind.STRING_LIST,
                        option_source="community_tags",
                        constraints=FieldConstraints(max_length=64, max_items=40),
                    ),
                )
                if revision >= COMMUNITY_TAGS_REVISION
                else (
                    FormField(
                        id="showcase_tags",
                        label=localize(tr(t"submissions-application-forms-showcase-tags = Tags")),
                        control=ControlKind.SHOWCASE_TAGS if revision >= 9 else ControlKind.MULTI_CHOICE,
                        value_kind=ValueKind.SHOWCASE_TAG_LIST if revision >= 9 else ValueKind.STRING_LIST,
                        option_source="approved_showcase_tags",
                        constraints=FieldConstraints(max_items=40)
                        if revision >= 9
                        else FieldConstraints(max_length=64, max_items=40),
                        required_capability="showcase_tag_values" if revision >= 9 else None,
                        proposals_field="showcase_tag_proposals" if grouped else None,
                    ),
                )
            ),
            *(
                (
                    _proposal_field(
                        "showcase_tag_proposals",
                        tr(t"submissions-propose-showcase-tags = Other tags"),
                        localize,
                        max_items=5,
                        helped=True,
                        edits=revision >= UNOFFICIAL_TAG_EDIT_REVISION,
                    ),
                )
                if grouped and revision < COMMUNITY_TAGS_REVISION
                else ()
            ),
            *(
                (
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
                )
                if revision >= COMMUNITY_TAGS_REVISION
                else ()
            ),
        ),
    )
    schematic_rights = (
        FormField(
            id="schematic_visibility",
            label=localize(tr(t"submissions-application-forms-schematic-visibility = Who can download the schematic")),
            help_text=localize(
                tr(t"submissions-choose-explicitly-publication = Nothing is published unless you choose Anyone.")
            ),
            control=ControlKind.CHOICE,
            value_kind=ValueKind.STRING,
            required=True,
            purposes=_SUBMIT_ONLY,
            options=(
                ChoiceOption(
                    "reviewer_only",
                    localize(tr(t"submissions-application-forms-reviewer-only = Staff reviewers only")),
                ),
                ChoiceOption(
                    "public_download", localize(tr(t"submissions-application-forms-public-download = Anyone"))
                ),
            ),
        ),
        FormField(
            id="schematic_license",
            label=localize(tr(t"submissions-public-schematic-license = Schematic license")),
            control=ControlKind.CHOICE,
            value_kind=ValueKind.STRING,
            required=True,
            options=_license_options(localize),
            visible_when=VisibilityRule("schematic_visibility", VisibilityOperator.EQUALS, "public_download"),
            purposes=_SUBMIT_ONLY,
        ),
        FormField(
            id="rights_attestation",
            label=localize(
                tr(
                    t"submissions-i-permission-distribute = I "
                    t"have permission to distribute this schematic under the selected license."
                )
            ),
            control=ControlKind.BOOLEAN,
            value_kind=ValueKind.BOOLEAN,
            required=True,
            constraints=FieldConstraints(must_equal=True),
            visible_when=VisibilityRule("schematic_visibility", VisibilityOperator.EQUALS, "public_download"),
            purposes=_SUBMIT_ONLY,
        ),
    )
    completion: tuple[FormField, ...] = (
        FormField(
            id="completion",
            label=localize(tr(t"submissions-completion-date-context = When it was finished")),
            control=ControlKind.TEXT,
            value_kind=ValueKind.STRING,
            constraints=FieldConstraints(max_length=200),
            edit_rules=EditRules(constraints=FieldConstraints(max_length=100)),
        ),
    )
    if revision >= COMPLETION_DATE_REVISION:
        completion = (
            FormField(
                id="completion_date",
                label=localize(tr(t"submissions-completion-date-context = When it was finished")),
                help_text=localize(
                    tr(t"submissions-completion-date-help = A year, month or day, such as 2019, 2019-03 or 2019-03-14.")
                ),
                control=ControlKind.TEXT,
                value_kind=ValueKind.PARTIAL_DATE,
            ),
            FormField(
                id="completion_evidence",
                label=localize(tr(t"submissions-completion-evidence = How you know")),
                help_text=localize(
                    tr(t"submissions-completion-evidence-help = Such as the video or message it was first shown in.")
                ),
                control=ControlKind.TEXT,
                value_kind=ValueKind.STRING,
                constraints=FieldConstraints(max_length=200),
            ),
            # Builds saved before this revision may have free text instead of a date. Edits show
            # it until someone gives the date, which replaces it.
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
    iteration: tuple[FormField, ...] = ()
    if revision >= ITERATION_LINK_REVISION:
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
    legacy_disclosure = (
        FormField(
            id="ai_generated",
            label=localize(tr(t"submissions-ai-generated-ai = AI-generated or AI-assisted")),
            control=ControlKind.BOOLEAN,
            value_kind=ValueKind.BOOLEAN,
            required=True,
            default_factory=bool,
            purposes=_SUBMIT_ONLY,
        ),
    )
    disclosures = (
        *(legacy_disclosure if revision < IMPORT_PROVENANCE_REVISION else ()),
        FormField(
            id="sponsor_attribution",
            label=localize(sponsor_label),
            control=ControlKind.BOOLEAN,
            value_kind=ValueKind.BOOLEAN,
            default_factory=bool,
            origins=frozenset({SubmissionOrigin.PAPER}),
            purposes=_SUBMIT_ONLY,
        ),
    )
    verification = (
        *(
            (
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
            )
            if revision >= COMMUNITY_TAGS_REVISION
            else ()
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
    links = _links_and_location(localize, revision)

    if revision >= SECTION_ORDER_REVISION:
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
            links,
            FormSection(
                id="publishing",
                title=localize(tr(t"submissions-before-submitting = Before you submit")),
                fields=(*schematic_rights, *disclosures),
            ),
        )
    else:
        common = (
            FormSection(
                id="identity",
                title=(
                    localize(tr(t"submissions-name-and-credits = Name and credits"))
                    if revision >= 5
                    else localize(tr(t"submissions-application-forms-build-identity = Name and creators"))
                ),
                fields=(display_name, description, credits),
            ),
            FormSection(
                id="dimensions_versions",
                title=localize(tr(t"submissions-dimensions-versions = Size and version")),
                fields=(*build_size, *versions),
            ),
            tags,
            FormSection(
                id="rights_privacy",
                title=localize(tr(t"submissions-schematic-rights-privacy = Schematic sharing")),
                fields=schematic_rights,
            ),
            FormSection(
                id="submission_context",
                title=localize(
                    tr(t"submissions-application-forms-origin = About this submission")
                    if revision == 2
                    else tr(t"submissions-about-submission = About this submission")
                ),
                edit_title=localize(tr(t"build-edit-form-about = About this build")),
                fields=(*completion, *disclosures),
            ),
            links,
        )
    patterns = (_pattern_section(localize, revision),) if revision >= 8 else ()
    return FormManifest(
        schema_id=CURRENT_SUBMISSION_SCHEMA,
        revision=revision,
        minimum_protocol=CURRENT_SUBMISSION_PROTOCOL,
        maximum_protocol=CURRENT_SUBMISSION_PROTOCOL,
        common_sections=common,
        categories=(
            _door_form(localize, revision),
            _extender_form(localize, revision),
            *(
                CategoryForm(
                    code,
                    localize(label),
                    (
                        FormSection(
                            id="entrance_opening",
                            title=localize(tr(t"entrance-opening = Entrance opening")),
                            fields=_opening_fields(localize, revision),
                        ),
                        *patterns,
                        _entrance_timing_section(localize, revision),
                    )
                    if code == "entrance" and revision >= ENTRANCE_OPENING_REVISION
                    else (*patterns, _entrance_timing_section(localize, revision))
                    if code == "entrance" and revision >= MEASUREMENT_PRECISION_REVISION
                    else patterns,
                    ("entrance_opening", "build_size", "door_timing", *_SECTIONS_AFTER_BUILD)
                    if code == "entrance" and revision >= ENTRANCE_OPENING_REVISION
                    else ("build_size", "door_timing", *_SECTIONS_AFTER_BUILD)
                    if code == "entrance" and revision >= MEASUREMENT_PRECISION_REVISION
                    else ("build_size", *_SECTIONS_AFTER_BUILD)
                    if revision >= SECTION_ORDER_REVISION
                    else (),
                )
                for code, label in (
                    ("utility", tr(t"submissions-application-forms-utility = Utility")),
                    ("entrance", tr(t"submissions-application-forms-entrance = Entrance")),
                    ("other", tr(t"submissions-application-forms-other = Other")),
                )
            ),
        ),
    )


# Revision 12 order after a category's own measurements: versions, classification, then who made
# the build and the one-off submission questions.
_SECTIONS_AFTER_BUILD = ("versions", "patterns", "tags", "identity", "links_location", "publishing")


def _opening_fields(localize: Callable[[Text], str], revision: int) -> tuple[FormField, ...]:
    opening_width = (
        tr(t"submissions-application-forms-opening-width = Opening width")
        if revision == 2
        else tr(t"submissions-clear-opening-width = Clear opening width")
    )
    opening_height = (
        tr(t"submissions-application-forms-opening-height = Opening height")
        if revision == 2
        else tr(t"submissions-clear-opening-height = Clear opening height")
    )
    opening_depth = (
        tr(t"submissions-application-forms-opening-depth = Opening depth")
        if revision == 2
        else tr(t"submissions-clear-opening-depth = Clear opening depth")
    )
    return (
        _integer_field("opening_width", opening_width, localize, required=True, maximum=512),
        _integer_field("opening_height", opening_height, localize, required=True, maximum=512),
        _integer_field("opening_depth", opening_depth, localize, required=revision < 4, maximum=512),
    )


def _door_form(localize: Callable[[Text], str], revision: int) -> CategoryForm:
    opening = _opening_fields(localize, revision)
    # The door type decides how the opening is read: width by height is ordered only for doors.
    door_type = FormField(
        id="door_orientation",
        label=localize(tr(t"submissions-application-forms-door-orientation = Door type")),
        control=ControlKind.CHOICE,
        value_kind=ValueKind.STRING,
        required=True,
        edit_rules=EditRules(required=False),
        options=(
            ChoiceOption("door", localize(tr(t"submissions-application-forms-door = Door"))),
            ChoiceOption("skydoor", localize(tr(t"submissions-application-forms-skydoor = Skydoor"))),
            ChoiceOption("trapdoor", localize(tr(t"submissions-application-forms-trapdoor = Trapdoor"))),
        ),
    )
    if revision >= DOOR_EXPANSION_REVISION:
        opening += (
            FormField(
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
            ),
        )
    ordered = revision >= SECTION_ORDER_REVISION
    return CategoryForm(
        code="door",
        label=localize(tr(t"submissions-application-forms-door = Door")),
        sections=(
            FormSection(
                id=DOOR_GEOMETRY_SECTION_ID,
                title=localize(
                    tr(t"submissions-door-type-opening = Door type and size")
                    if ordered
                    else tr(t"submissions-application-forms-door-geometry = Door size and door type")
                ),
                fields=(door_type, *opening) if ordered else (*opening, door_type),
            ),
            _pattern_section(localize, revision),
            _entrance_timing_section(localize, revision),
        ),
        section_order=(DOOR_GEOMETRY_SECTION_ID, "build_size", "door_timing", *_SECTIONS_AFTER_BUILD)
        if ordered
        else (),
    )


def _entrance_timing_section(localize: Callable[[Text], str], revision: int) -> FormSection:
    timings = _door_timing_fields(localize, revision)
    if revision >= TIMING_CONVENTION_REVISION:
        timings += (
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
        )
    return FormSection(
        id="door_timing",
        title=localize(tr(t"submissions-optional-default-timing = Timings")),
        fields=timings,
    )


def _door_timing_fields(localize: Callable[[Text], str], revision: int) -> tuple[FormField, ...]:
    opening = _duration_field(
        "opening_time", tr(t"submissions-application-forms-opening-time = Opening time"), localize
    )
    visible_opening = _duration_field(
        "visible_opening_time", tr(t"submissions-visible-opening-time = Visible opening time"), localize
    )
    closing = _duration_field(
        "closing_time", tr(t"submissions-application-forms-closing-time = Closing time"), localize
    )
    visible_closing = _duration_field(
        "visible_closing_time", tr(t"submissions-visible-closing-time = Visible closing time"), localize
    )
    if revision < RESET_TIMES_REVISION:
        return opening, visible_opening, closing, visible_closing
    # Ordering by direction keeps each motion together.
    timings = (
        opening,
        visible_opening,
        _duration_field("opening_reset_time", tr(t"submissions-opening-reset-time = Opening reset time"), localize),
        closing,
        visible_closing,
        _duration_field("closing_reset_time", tr(t"submissions-closing-reset-time = Closing reset time"), localize),
    )

    if revision < MEASUREMENT_PRECISION_REVISION:
        return timings
    if revision >= GROUPED_CONTROLS_REVISION:
        # Most posts give one opening and one closing time; the rest are for specialists.
        timings = tuple(
            replace(
                timing,
                detail=timing.id not in {"opening_time", "closing_time"},
                approximate_field=f"{timing.id}_approximate",
            )
            for timing in timings
        )
    labels = (
        tr(t"submissions-opening-time-approximate = Opening time is approximate"),
        tr(t"submissions-visible-opening-time-approximate = Visible opening time is approximate"),
        tr(t"submissions-opening-reset-time-approximate = Opening reset time is approximate"),
        tr(t"submissions-closing-time-approximate = Closing time is approximate"),
        tr(t"submissions-visible-closing-time-approximate = Visible closing time is approximate"),
        tr(t"submissions-closing-reset-time-approximate = Closing reset time is approximate"),
    )
    return tuple(
        field
        for timing, label in zip(timings, labels, strict=True)
        for field in (
            timing,
            _approximate_field(
                f"{timing.id}_approximate", label, localize, detail=revision >= GROUPED_CONTROLS_REVISION
            ),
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


def _extender_form(localize: Callable[[Text], str], revision: int) -> CategoryForm:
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
            _pattern_section(localize, revision),
            FormSection(
                id="extender_timing",
                title=localize(tr(t"submissions-optional-default-timing = Timings")),
                fields=(
                    _duration_field(
                        "extension_time", tr(t"submissions-application-forms-extension-time = Extension time"), localize
                    ),
                    _duration_field(
                        "retraction_time",
                        tr(t"submissions-application-forms-retraction-time = Retraction time"),
                        localize,
                    ),
                    *(
                        (
                            _duration_field(
                                "extension_reset_time",
                                tr(t"vocabulary-record-fact-extension-reset = Extension reset time"),
                                localize,
                            ),
                            _duration_field(
                                "retraction_reset_time",
                                tr(t"vocabulary-record-fact-retraction-reset = Retraction reset time"),
                                localize,
                            ),
                        )
                        if revision >= EXTENDER_RESET_TIMES_REVISION
                        else ()
                    ),
                ),
            ),
        ),
        section_order=(
            ("extender_geometry", "build_size", "extender_timing", *_SECTIONS_AFTER_BUILD)
            if revision >= SECTION_ORDER_REVISION
            else ()
        ),
    )


def _valid_link_list(value: JSONValue, _related: Mapping[str, JSONValue]) -> bool:
    return (
        isinstance(value, Sequence)
        and not isinstance(value, str)
        and all(isinstance(url, str) and MediaLink.is_web_url(url) for url in value)
    )


def _links_and_location(localize: Callable[[Text], str], revision: int) -> FormSection:
    """External references for submissions, and location details for saved-build editing."""

    def links(field_id: str, label: Text) -> FormField:
        return FormField(
            id=field_id,
            label=localize(label),
            help_text=localize(tr(t"build-edit-form-one-per-line = One link per line.")),
            control=ControlKind.TEXT,
            value_kind=ValueKind.STRING_LIST,
            repeatable=True,
            constraints=FieldConstraints(max_length=2048, max_items=100)
            if revision >= 6
            else FieldConstraints(max_items=100),
            rules=(FieldRule("absolute_web_urls", FieldErrorCode.WRONG_TYPE, _valid_link_list),),
            required_capability="repeatable_text",
            purposes=frozenset({FormPurpose.SUBMIT, FormPurpose.EDIT}) if revision >= 6 else _EDIT_ONLY,
        )

    def text(field_id: str, label: Text, max_length: int) -> FormField:
        return FormField(
            id=field_id,
            label=localize(label),
            control=ControlKind.TEXT,
            value_kind=ValueKind.STRING,
            constraints=FieldConstraints(max_length=max_length),
            purposes=_EDIT_ONLY,
        )

    link_fields = (
        (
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
        )
        if revision >= GROUPED_CONTROLS_REVISION
        else (
            links("image_urls", tr(t"build-edit-form-images = Image links")),
            links("video_urls", tr(t"build-edit-form-videos = Video links")),
            links("world_download_urls", tr(t"build-edit-form-world-downloads = World download links")),
        )
    )
    return FormSection(
        id="links_location",
        title=(
            localize(tr(t"submissions-external-links = External links"))
            if revision >= 6
            else localize(tr(t"build-edit-form-links-location = Links and location"))
        ),
        edit_title=localize(tr(t"build-edit-form-links-location = Links and location")),
        fields=(
            *link_fields,
            text("server_ip", tr(t"build-edit-form-server = Server address"), 500),
            text("coordinates", tr(t"build-edit-form-coordinates = Coordinates"), 500),
            text("command_to_get_to_build", tr(t"build-edit-form-command = Command to get there"), 2_000),
        ),
    )


def _pattern_section(localize: Callable[[Text], str], revision: int) -> FormSection:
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
                proposals_field="pattern_proposals" if revision >= GROUPED_CONTROLS_REVISION else None,
            ),
            _proposal_field(
                "pattern_proposals",
                tr(t"submissions-propose-missing-patterns = Other patterns"),
                localize,
                max_items=5,
                helped=True,
                edits=revision >= UNOFFICIAL_TAG_EDIT_REVISION,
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
        constraints=FieldConstraints(minimum=0),
    )


def _license_options(localize: Callable[[Text], str]) -> tuple[ChoiceOption, ...]:
    return tuple(
        ChoiceOption(value, localize(label))
        for value, label in (
            ("cc0_1_0", tr(t"submissions-application-forms-cc = CC0 1.0")),
            ("cc_by_4_0", tr(t"submissions-application-forms-cc-by = CC BY 4.0")),
            ("cc_by_sa_4_0", tr(t"submissions-cc-by-sa = CC BY-SA 4.0")),
            ("cc_by_nd_4_0", tr(t"submissions-cc-by-nd = CC BY-ND 4.0")),
            ("cc_by_nc_4_0", tr(t"submissions-cc-by-nc = CC BY-NC 4.0")),
            ("cc_by_nc_sa_4_0", tr(t"submissions-cc-by-nc-sa = CC BY-NC-SA 4.0")),
            ("cc_by_nc_nd_4_0", tr(t"submissions-cc-by-nc-nd = CC BY-NC-ND 4.0")),
        )
    )
