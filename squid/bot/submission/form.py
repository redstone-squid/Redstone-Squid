"""Create or resume a submission draft from supplied slash-command options."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from functools import partial
from typing import Any, override
from uuid import uuid4, uuid7

import discord

import squid_ui as ui
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.build_label import build_reference
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.build_card import BuildCard
from squid.bot.submission.draft_intake import receive_attachments
from squid.bot.submission.input import optional_text, split_values
from squid.bot.submission.parse import parse_dimensions, parse_hallway_dimensions
from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
from squid.bot.submission.ui.sections import field_names
from squid.bot.ui import error_node
from squid.core.builds.domain import BuildCategory, BuildSpec, DoorTypeLiteral
from squid.core.builds.domain.models import BuildCategoryLiteral
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.form import FormManifest, SubmissionOrigin, match_choice
from squid.core.builds.models import Build
from squid.core.submissions.application.credit_text import parse_credit_lines
from squid.core.submissions.application.prefill import prefill_submission
from squid.core.submissions.domain import DraftChange, DraftChangeKey, FieldOperation, FieldOperationKind
from squid.core.submissions.domain.identity import discord_uuid7
from squid.core.versions.domain import MinecraftVersion
from squid_i18n import Text, md_tr, tr
from squid_ui.ext.discord import Request, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.routing import RouteRef

router = AppRoutes()

type SubmissionForm = DraftEditorScreen | ui.LayoutNode[ComponentsV2Target, Request]

BUILD_KINDS: dict[BuildCategoryLiteral, Text] = {
    "Door": tr(t"command-build-submit-choice-category-door = Door"),
    "Extender": tr(t"command-build-submit-choice-category-extender = Extender"),
    "Utility": tr(t"command-build-submit-choice-category-utility = Utility"),
    "Entrance": tr(t"command-build-submit-choice-category-entrance = Entrance"),
    "Other": tr(t"command-build-submit-choice-category-other = Other"),
}


class VariationScreen(Screen[None, Any, RedstoneSquid]):
    build: Build
    split: bool = False

    policy = ResponseSpec(audience="personal", timeout=600)
    created: bool = ui.state(False)

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        if self.created:
            account = self.mention("account")
            return (
                ui.note(tr(t"variation-created-account = Draft created. Reopen it from the Builds tab of {account}.")),
            )
        label = build_reference(self.build)
        identifier = self.build.id
        if self.split:
            return (
                ui.heading(tr(t"split-title = Split build #{identifier!s} · {label}")),
                ui.paragraph(
                    tr(
                        t"split-details = Copy measurements and credit names into a separate draft. Add evidence and a completion date for the new build. Edit the original separately to remove anything that belongs only to the copy."
                    )
                ),
                ui.action_row(ui.action(tr(t"split-create = Create independent draft"), self._split)),
            )
        title = tr(t"variation-describe = Describe your changes")
        return (
            ui.heading(tr(t"variation-title = Variation of #{identifier!s} · {label}")),
            ui.paragraph(
                tr(
                    t"variation-details = Review the copied measurements and credits in your new draft. Add your own evidence and completion date."
                )
            ),
            ui.form_trigger(
                title,
                ui.forms.FormSpec(
                    title,
                    (
                        ui.forms.TextAreaField(
                            key="changes",
                            label=tr(t"variation-note = What changed from the original?"),
                            maximum=500,
                        ),
                    ),
                ),
                on_submit=self._create,
            ),
        )

    @override
    def resume_at(self) -> RouteRef | None:
        return None if self.created else self.opened_from

    async def _create(self, event: ui.SubmitEvent[AppRequest]) -> None:
        await self._draft(event.context, str(event.values["changes"]))

    async def _split(self, event: ui.PressEvent[AppRequest]) -> None:
        await self._draft(event.context, None)

    async def _draft(self, request: AppRequest, note: str | None) -> None:
        await ensure_account(request)
        actor = await request.client.actors.resolve(request, refresh=True)
        application = request.client.application_for(actor)
        editor = application.submission_finalization.editor
        if editor is None:
            raise ScreenUnavailable(tr(t"variation-unavailable = Variations are unavailable."))
        category = self.build.category.value.lower()
        manifest = await application.submission_forms.manifest(locale=None)
        draft = await editor.create(
            self.build.id,
            category,
            manifest.capabilities_for(category),
            None,
            iteration_note=note,
            split_revision=self.build.revision if self.split else None,
            origin=SubmissionOrigin.DISCORD,
        )
        self.created = True
        await DraftEditorScreen.open(request, draft_id=draft.snapshot.id)


@router.route("/builds/{build_id}/variation")
async def start_variation(request: AppRequest, build_id: int) -> VariationScreen:
    return VariationScreen(await request.client.current_application().build_queries.get_public(build_id))


@router.route("/builds/{build_id}/split")
async def start_split(request: AppRequest, build_id: int) -> VariationScreen:
    return VariationScreen(await request.client.current_application().build_queries.get_public(build_id), split=True)


class BuildKindScreen(Screen[None, Any, RedstoneSquid]):
    """Ask what a new build is, then open its draft with the options already given to the command."""

    open_form: Callable[[AppRequest, BuildCategoryLiteral], Awaitable[SubmissionForm]]
    kinds: Sequence[BuildCategoryLiteral]

    policy = ResponseSpec(audience="personal", timeout=600)
    opened: bool = ui.state(False)

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        if self.opened:
            account = self.mention("account")
            return (ui.note(tr(t"submit-kind-opened = Draft created. Reopen it from the Builds tab of {account}.")),)
        return (
            ui.heading(tr(t"submit-kind-heading = What are you submitting?")),
            ui.action_row(*(ui.action(BUILD_KINDS[kind], partial(self._choose, kind)) for kind in self.kinds)),
        )

    async def _choose(self, kind: BuildCategoryLiteral, event: ui.PressEvent[AppRequest]) -> None:
        form = await self.open_form(event.context, kind)
        self.opened = isinstance(form, DraftEditorScreen)
        await event.context.respond(form, audience="personal")


async def open_submission_form(
    request: AppRequest,
    category: BuildCategoryLiteral,
    *,
    name: str | None = None,
    door_size: str | None = None,
    door_type: DoorTypeLiteral | None = None,
    build_size: str | None = None,
    creators: str | None = None,
    versions: str | None = None,
    patterns: str | None = None,
    restrictions: str | None = None,
    description: str | None = None,
    file: discord.Attachment | None = None,
    file_2: discord.Attachment | None = None,
    file_3: discord.Attachment | None = None,
    file_4: discord.Attachment | None = None,
) -> SubmissionForm:
    """Submit a build. Every option is optional; fill in the rest in the form that opens."""
    uploader_account_id = await ensure_account(request)

    if category != "Door" and (door_size is not None or door_type is not None):
        return error_node(
            tr(t"submit-inapplicable-options = Options do not apply"),
            tr(t"submit-door-options-only = Door size and orientation can only be supplied for doors."),
        )
    if category not in {"Door", "Extender"} and patterns is not None:
        return error_node(
            tr(t"submit-inapplicable-options = Options do not apply"),
            tr(t"submit-pattern-options-only = Patterns can only be supplied for doors and extenders."),
        )
    category_code = category.lower()
    spec = BuildSpec(display_name=optional_text(name) if name is not None else None).with_category(
        BuildCategory(category)
    )
    if door_size is not None:
        try:
            door_dimensions = parse_hallway_dimensions(door_size)
        except ValueError:
            return error_node(
                tr(t"bot-submission-submit-check-door-size = Check the door size"),
                md_tr(
                    t"submit-door-size-format = Write it as width x height x depth, such as `2x2x1` or `2x2`.",
                ),
            )
        assert spec.door is not None
        spec = replace(spec, details=replace(spec.door, door_dimensions=door_dimensions))
    if build_size is not None:
        try:
            spec = replace(spec, dimensions=parse_dimensions(build_size))
        except ValueError:
            return error_node(
                tr(t"bot-submission-submit-check-build-size = Check the build dimensions"),
                md_tr(
                    t"submit-build-size-format = Write it as width x height x depth, such as `5x7x4`.",
                ),
            )
    if patterns is not None:
        spec = replace(spec, patterns=tuple(split_values(patterns)))
    if creators is not None:
        spec = replace(spec, credits=tuple(parse_credit_lines("\n".join(split_values(creators)))))
    if restrictions is not None:
        grouped = await request.client.current_application().builds.sort_restrictions(split_values(restrictions))
        spec = replace(
            spec,
            wiring_placement_restrictions=tuple(grouped["wiring-placement"]),
            animated_restrictions=tuple(grouped["animated"]),
            component_restrictions=tuple(grouped["component"]),
            miscellaneous_restrictions=tuple(grouped["miscellaneous"]),
        )
    if door_type is not None:
        assert spec.door is not None
        spec = replace(spec, details=replace(spec.door, orientation=door_type))
    if description is not None and (parsed_description := optional_text(description)) is not None:
        spec = replace(spec, description=parsed_description)

    forms = request.client.current_application().submission_forms
    if versions is not None and (version := optional_text(versions)) is not None:
        if version.casefold() == "java":
            entry = EditionClaims("Java")
        elif version.casefold() == "bedrock":
            entry = EditionClaims("Bedrock")
        else:
            options = await forms.options("approved_source_versions", category_code, locale=None)
            selected = match_choice(version, options.options) or match_choice(f"Java {version}", options.options)
            if selected is None:
                return error_node(
                    tr(t"submit-check-minecraft-version = Check the Minecraft version"),
                    tr(t"submit-choose-known-edition-release = Enter Java, Bedrock, or a release from the catalogue."),
                )
            release = MinecraftVersion.parse(selected)
            entry = EditionClaims(release.edition, (ReleaseClaim("exact", release.number),))
        spec = replace(spec, compatibility=BuildCompatibility((entry,)))
    manifest = await forms.manifest(locale=None)
    # Derive the draft ID from the interaction so a retried command reopens the same draft.
    draft_id = (
        discord_uuid7(request.interaction.id, f"discord-submission:{request.interaction.id}")
        if request.interaction is not None
        else uuid7()
    )
    application = request.client.application_for(await request.client.actors.resolve(request, refresh=True))
    stored = await application.submission_drafts.create(
        await application.submission_drafts.compose(
            draft_id=draft_id,
            owner_account_id=uploader_account_id,
            category=category_code,
            origin=SubmissionOrigin.DISCORD,
            client_capabilities=manifest.capabilities_for(category_code),
            locale=None,
        )
    )
    unresolved: tuple[str, ...] = ()
    if stored.snapshot.revision == 0:
        prefill = await prefill_submission(spec, application.submission_forms, origin=SubmissionOrigin.DISCORD)
        unresolved = prefill.unresolved
        answers = dict(prefill.answers)
        await application.submission_drafts.apply_change(
            draft_id,
            DraftChange(
                0,
                "discord-intake",
                DraftChangeKey(f"initial:{draft_id}"),
                tuple(FieldOperation(uuid4(), key, FieldOperationKind.SET, value) for key, value in answers.items()),
            ),
            locale=None,
        )
    await receive_attachments(
        application,
        draft_id,
        tuple(attachment for attachment in (file, file_2, file_3, file_4) if attachment is not None),
    )
    screen = await DraftEditorScreen.load(
        request.client,
        draft_id,
        changes=request.client.topic_bus.topic("submission_draft", str(draft_id)),
        resolve_actor=partial(request.client.actors.resolve, request, refresh=True),
        render_card=partial(BuildCard.for_invocation, request.client),
        notice=_unused_values_notice(unresolved, manifest, category_code),
    )
    if any(item.kind == "schematic" for item in screen.workspace.attachments):
        screen.workspace.schematic_added.set()
    return screen


def _unused_values_notice(field_ids: Sequence[str], manifest: FormManifest, category: str) -> ui.TextLike:
    """Name the command options whose values the form could not accept, or return empty text.

    Prefill drops values the form rejects, such as a "5 wide" door whose height and depth are
    "not applicable", so the submitter can fill those fields in again.
    """
    if not field_ids:
        return ""
    fields = field_names(manifest, category, field_ids)
    return md_tr(
        t"draft-editor-unused-options = Some values from the command could not be used: {fields}. Fill them in below.",
    )
