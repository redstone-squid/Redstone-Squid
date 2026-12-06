"""Create or resume a submission draft from supplied slash-command options."""

from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from uuid import uuid4, uuid7

import discord

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.routes import AppRequest
from squid.bot.submission.build_card import BuildCard
from squid.bot.submission.draft_intake import receive_attachments
from squid.bot.submission.input import optional_text, split_values
from squid.bot.submission.parse import parse_dimensions, parse_hallway_dimensions
from squid.bot.submission.ui.drafts import DraftEditorScreen, field_names
from squid.bot.ui import error_node
from squid.core.actors import ActingContext
from squid.core.builds.domain import BuildCategory, BuildSpec, DoorOrientationLiteral
from squid.core.builds.domain.models import BuildCategoryLiteral
from squid.core.builds.form import FormManifest, SubmissionOrigin
from squid.core.submissions.application.credit_text import parse_credit_lines
from squid.core.submissions.application.prefill import prefill_submission
from squid.core.submissions.domain import DraftChange, DraftChangeKey, FieldOperation, FieldOperationKind
from squid.core.submissions.domain.identity import discord_uuid7
from squid_i18n import md_tr, tr
from squid_ui.ext.discord.target_types import ComponentsV2Target


async def open_submission_form(
    request: AppRequest,
    *,
    category: BuildCategoryLiteral = "Door",
    name: str | None = None,
    door_size: str | None = None,
    door_type: DoorOrientationLiteral | None = None,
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
) -> DraftEditorScreen | sl.LayoutNode[ComponentsV2Target, sd.Request] | None:
    """Submit a build. Every option is optional; fill in the rest in the form that opens."""
    uploader_account_id = await ensure_account(request, request.client.services.accounts)

    if category != "Door" and (door_size is not None or door_type is not None):
        return error_node(
            tr(t"submit-inapplicable-options = Options do not apply"),
            tr(t"submit-door-options-only = Opening size and orientation can only be supplied for doors."),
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
                tr(t"bot-submission-submit-check-door-size = Check the opening size"),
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
    if door_type is not None:
        assert spec.door is not None
        spec = replace(spec, details=replace(spec.door, orientation=door_type))
    if patterns is not None:
        spec = replace(spec, patterns=tuple(split_values(patterns)))
    if creators is not None:
        spec = replace(spec, credits=tuple(parse_credit_lines("\n".join(split_values(creators)))))
    if restrictions is not None:
        grouped = await request.client.services.builds.sort_restrictions(
            split_values(restrictions), context=ActingContext.current()
        )
        spec = replace(
            spec,
            wiring_placement_restrictions=tuple(grouped["wiring-placement"]),
            animated_restrictions=tuple(grouped["animated"]),
            component_restrictions=tuple(grouped["component"]),
            miscellaneous_restrictions=tuple(grouped["miscellaneous"]),
        )
    if description is not None and (parsed_description := optional_text(description)) is not None:
        spec = replace(spec, description=parsed_description)

    services = request.client.services
    manifest = await services.submission_forms.manifest(locale=None, context=ActingContext.current())
    # Derive the draft ID from the interaction so a retried command reopens the same draft.
    draft_id = (
        discord_uuid7(request.interaction.id, f"discord-submission:{request.interaction.id}")
        if request.interaction is not None
        else uuid7()
    )
    actor = await request.client.actors.resolve(request, refresh=True)
    stored = await services.submission_drafts.create(
        draft_id=draft_id,
        owner_account_id=uploader_account_id,
        category=category_code,
        origin=SubmissionOrigin.DISCORD,
        client_capabilities=frozenset(
            field.required_capability
            for field in manifest.fields_for(category_code)
            if field.required_capability is not None
        ),
        locale=None,
        context=ActingContext.for_actor(actor),
    )
    unresolved: tuple[str, ...] = ()
    if stored.snapshot.revision == 0:
        prefill = await prefill_submission(spec, services.submission_forms, origin=SubmissionOrigin.DISCORD)
        unresolved = prefill.unresolved
        answers = dict(prefill.answers)
        if versions is not None and (version := optional_text(versions)) is not None:
            options = await services.submission_forms.options(
                "build_compatibility_versions", category_code, locale=None, context=ActingContext.for_actor(actor)
            )
            if any(option.value == version for option in options.options):
                answers["version_compatibility"] = version
            else:
                unresolved = (*unresolved, "version_compatibility")
        await services.submission_drafts.apply_change(
            draft_id,
            DraftChange(
                0,
                "discord-intake",
                DraftChangeKey(f"initial:{draft_id}"),
                tuple(FieldOperation(uuid4(), key, FieldOperationKind.SET, value) for key, value in answers.items()),
            ),
            locale=None,
            context=ActingContext.for_actor(actor),
        )
    await receive_attachments(
        services,
        draft_id,
        actor,
        tuple(attachment for attachment in (file, file_2, file_3, file_4) if attachment is not None),
    )
    return await DraftEditorScreen.load(
        services,
        draft_id,
        changes=request.client.topic_bus.topic("submission_draft", str(draft_id)),
        resolve_actor=partial(request.client.actors.resolve, request, refresh=True),
        render_card=lambda build: BuildCard(
            build,
            request.client.media_previews,
            schematic_summaries=request.client.services.schematic_summaries,
            published_media=request.client.services.published_build_media,
        ),
        notice=_unused_values_notice(unresolved, manifest, category_code),
    )


def _unused_values_notice(field_ids: Sequence[str], manifest: FormManifest, category: str) -> sl.TextLike:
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
