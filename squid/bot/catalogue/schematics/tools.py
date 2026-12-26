"""Schematic actions and their results within a build detail panel."""

import asyncio
from collections.abc import Callable, Iterator
from typing import Any, cast, override
from uuid import UUID

import anyio

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.actors import invocation_context
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue import build
from squid.bot.catalogue.schematics.presentation import (
    WRITABLE_EXTENSIONS,
    _describe,
)
from squid.bot.catalogue.schematics.video import VideoEditor
from squid.bot.lookup import pick
from squid.bot.routes import AppRequest
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants
from squid.core.actors import ActingContext
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import (
    BUILD_SCHEMATIC_DOWNLOAD_PRIVATE,
    BUILD_SCHEMATIC_VIEW_PRIVATE,
)
from squid.core.schematics.application import ConvertRequest, StoredSchematic, summarise_losses
from squid.core.schematics.application.video import VideoRenderRequest
from squid.core.schematics.domain.models import SchematicFormat
from squid.core.schematics.errors import SchematicRenderRefusedError
from squid.core.suggestions.domain import Suggestion
from squid_i18n import Text, md_tr
from squid_ui.ext.discord import ActionEvent, PressEvent, ResponseSpec, Screen, ScreenResultEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target


class _PrivateSchematics(Screen[None, Any, RedstoneSquid]):
    """Keep downloads and previews off the shared build card."""

    policy = ResponseSpec(audience="personal", timeout=300)

    def __init__(self, build_id: int, request: AppRequest, grants: Grants) -> None:
        self.tools = SchematicTools(build_id, client=request.client, grants=grants)

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        return (self.tools,)


class BuildSchematics(ui.Reactive):
    """Offer inline tools on personal cards and a private screen on shared cards."""

    expanded: bool = ui.state(False)

    def __init__(self, build_id: int, *, client: RedstoneSquid, grants: Grants, personal: bool) -> None:
        self.build_id = build_id
        ui.contribute(build.primary, self.actions)
        if personal:
            self.tools = SchematicTools(build_id, client=client, grants=grants, show_details=lambda: self.expanded)
            ui.contribute(build.sections, self.section)
        else:
            self.tools = None

    def actions(self, view: build.View) -> Iterator[ui.semantic.Action[AppRequest]]:
        if view.has_schematic:
            yield ui.action(
                tr(t"build-schematic-tools-hide = Hide schematic")
                if self.expanded
                else tr(t"build-schematic-tools-show = Schematic"),
                self.toggle,
                key="schematic-tools",
            )

    def section(self, view: build.View) -> SchematicTools | None:
        return self.tools if view.has_schematic else None

    async def toggle(self, event: PressEvent[RedstoneSquid]) -> None:
        if self.tools is None:
            request = event.context
            await request.respond(_PrivateSchematics(self.build_id, request, await Grants.load(request)))
            return
        self.expanded = not self.expanded


class SchematicTools(ui.Component[ComponentsV2Target, AppRequest]):
    """Own schematic actions, permission checks, and the latest generated result."""

    _conversion_version: Suggestion | None = ui.state(None)
    _schematic_result: ui.TextLike | None = ui.state(None)
    _asset: ui.assets.Asset | None = ui.state(None, opaque=True)
    _video_job_id: int | None = ui.state(None)
    _video_recipe: VideoRenderRequest = ui.state(VideoRenderRequest())

    def __init__(
        self,
        build_id: int,
        *,
        client: RedstoneSquid,
        grants: Grants,
        show_details: Callable[[], bool] | None = None,
    ) -> None:
        self._build_id = build_id
        self._client = client
        self.grants = grants
        self._show_details = show_details
        self._video_delivery_lock = asyncio.Lock()
        self._delivered_videos: set[int] = set()
        self._video_recipes: dict[int, VideoRenderRequest] = {}

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        if self._show_details is not None and not self._show_details():
            return ()
        nodes = list(self._schematic_nodes())
        if self._schematic_result is not None:
            nodes.append(ui.note(self._schematic_result))
        if self._asset is not None and self._asset.media_type.startswith("image/"):
            nodes.append(ui.media(self._asset, key="schematic-preview"))
        elif self._asset is not None:
            nodes.append(
                ui.download(
                    self._asset,
                    label=tr(t"bot-submission-build-browse-download-result = Download result"),
                    key="build-download",
                )
            )
        if self._conversion_version is not None:
            label = self._conversion_version.label
            nodes.append(ui.note(tr(t"schematic-convert-selected = Conversion release: {label}")))
        return nodes

    def _schematic_nodes(self) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        schematics = self._client.current_application().schematics
        if not schematics.available:
            return ()
        videos_enabled = schematics.videos is not None and schematics.videos.enabled
        return (
            ui.actions(
                ui.action(
                    tr(t"bot-submission-build-browse-download-schematic = Download"),
                    self._schematic_download,
                    key="schematic-download",
                    emoji="📥",
                ),
                ui.form_trigger(
                    tr(t"bot-submission-build-browse-convert-schematic = Other format or version"),
                    _ConvertForm().spec(),
                    key="convert",
                    on_submit=self._convert,
                ),
                ui.action(
                    tr(t"schematic-convert-release = Choose conversion release"),
                    sd.on_press(self._choose_conversion_version),
                    key="convert-version",
                ),
                self._conversion_version is not None
                and ui.action(
                    tr(t"schematic-convert-original = Keep original version"),
                    self._reset_conversion_version,
                    key="source-version",
                ),
                ui.form_trigger(
                    tr(t"schematic-conversion-maintenance = Conversion maintenance"),
                    _ConversionMaintenanceForm().spec(),
                    key="conversion-maintenance",
                    on_submit=self._convert_maintenance,
                ),
                ui.action(
                    tr(t"bot-submission-build-browse-render-schematic = Preview image"),
                    self._schematic_render,
                    key="schematic-render",
                ),
                videos_enabled
                and ui.action(
                    tr(t"schematic-video-action = Render video"), sd.on_press(self._open_video), key="guided-video"
                ),
                videos_enabled
                and self._video_job_id is not None
                and ui.action(
                    tr(t"schematic-video-refresh = Check video"),
                    sd.on_press(self._refresh_video),
                    key="video-refresh",
                ),
                ui.action(
                    tr(t"bot-submission-build-browse-schematic-info = Details"),
                    self._schematic_info,
                    key="schematic-info",
                ),
                key="schematic-actions",
                overflow="menu",
            ),
        )

    async def _primary(self, event: ui.ActionEvent[Any], private_access: PermissionNode) -> StoredSchematic | None:
        """Return the featured schematic if the actor may use it, otherwise tell them why not.

        `private_access` is the node for downloading or for viewing. Everyone may do what the
        schematic's publication allows; otherwise only its uploader and holders of the node may.
        """
        context = invocation_context()
        stored = await self._client.open(context).schematics.featured_for_build(self._build_id)
        if stored is None:
            await event.notice(tr(t"build-schematic-missing = This build has no schematic attached."))
            return None
        account_id = context.effective.linked_account_id
        is_uploader = account_id is not None and stored.uploaded_by_account_id == account_id
        publication = stored.publication
        downloading = private_access is BUILD_SCHEMATIC_DOWNLOAD_PRIVATE
        allowed = publication.is_public_downloadable if downloading else publication.is_public
        if not (allowed or is_uploader or await self.grants.allows(private_access)):
            await event.notice(
                tr(
                    t"build-schematic-view-only = This schematic can be viewed in 3D on the website, but not downloaded."
                )
                if publication.is_public
                else tr(t"build-schematic-not-public = This schematic is not publicly available.")
            )
            return None
        return stored

    async def _schematic_info(self, event: ui.PressEvent) -> None:
        stored = await self._primary(event, BUILD_SCHEMATIC_VIEW_PRIVATE)
        if stored is None:
            return
        schematics = self._client.current_application().schematics
        self._schematic_result = _describe(stored, render_skip=await schematics.explain_render_skip(stored))

    async def _schematic_download(self, event: ui.PressEvent) -> None:
        await self._convert_output(event, ConvertRequest(target_format=SchematicFormat.LITEMATIC))

    async def _schematic_render(self, event: ui.PressEvent) -> None:
        request = cast(AppRequest, event.context)
        request.client.command_limits.check(request.user.id, cost=4)
        if await self._primary(event, BUILD_SCHEMATIC_VIEW_PRIVATE) is None:
            return
        try:
            schematics = self._client.current_application().schematics
            rendered = await schematics.render_now(self._build_id, request=schematics.render_recipe())
        except SchematicRenderRefusedError as error:
            await event.notice(error.public_text())
            return
        self._asset = ui.file(rendered.png, filename=f"build-{self._build_id}-render.png")

    async def _open_video(self, event: PressEvent[RedstoneSquid]) -> None:
        request = event.context
        assert request.root is not None
        parent = request.root.component
        assert isinstance(parent, Screen)

        async def selected(result: ScreenResultEvent[VideoRenderRequest]) -> None:
            await self._submit_recipe(result, result.value)

        await parent.open_child(event, VideoEditor(self._video_recipe), on_result=selected)

    async def _submit_recipe(self, event: ActionEvent, recipe: VideoRenderRequest) -> None:
        request = cast(AppRequest, event.context)
        request.client.command_limits.check(request.user.id, cost=4)
        context = invocation_context()
        stored = await self._primary(event, BUILD_SCHEMATIC_VIEW_PRIVATE)
        if stored is None:
            return
        if context.effective.linked_account_id is None:
            await ensure_account(request)
            # The bound actor and the account cache still say this user has no account.
            context = await request.client.actors.acting_context(
                request, context.session_id, "schematic_video_submission"
            )
        await self._queue_recipe(request, stored, context, recipe, event)

    async def _queue_recipe(
        self,
        request: AppRequest,
        stored: StoredSchematic,
        context: ActingContext,
        recipe: VideoRenderRequest,
        event: ui.ActionEvent[Any],
    ) -> None:
        service = self._client.open(context).schematics.videos
        assert service is not None
        status = await service.submit_video(self._build_id, stored.id, recipe)
        self._video_recipe = recipe
        self._video_recipes[status.id] = recipe
        self._video_job_id = status.id
        job_id = status.id
        await event.notice(
            md_tr(t"schematic-video-queued = Video #{job_id} queued. I'll attach it here when it is ready.")
        )
        request.client.background_tasks.start(
            self._follow_video(request, status.id, session_id=context.session_id), name=f"schematic-video-{status.id}"
        )

    async def _follow_video(self, request: AppRequest, job_id: int, *, session_id: UUID | None = None) -> None:
        with anyio.move_on_after(600):
            while request.interaction is not None and not request.interaction.is_expired():
                if await self._deliver_video(request, job_id, session_id=session_id):
                    return
                await anyio.sleep(2)

    async def _refresh_video(self, event: PressEvent[RedstoneSquid]) -> None:
        request = event.context
        if self._video_job_id is not None and not await self._deliver_video(
            request, self._video_job_id, repeat=True, session_id=invocation_context().session_id
        ):
            await event.notice(tr(t"schematic-video-pending = The video is still rendering."))

    async def _deliver_video(
        self, request: AppRequest, job_id: int, *, repeat: bool = False, session_id: UUID | None = None
    ) -> bool:
        async with self._video_delivery_lock:
            # Explicit checks should show the result even after automatic delivery.
            if not repeat and job_id in self._delivered_videos:
                return True
            delivered = await self._deliver_video_once(request, job_id, session_id)
            if delivered and request.interaction is not None and not request.interaction.is_expired():
                self._delivered_videos.add(job_id)
            return delivered

    async def _deliver_video_once(self, request: AppRequest, job_id: int, session_id: UUID | None) -> bool:
        context = await request.client.actors.acting_context(request, session_id, "schematic_video_delivery")
        service = self._client.open(context).schematics.videos
        if service is None or context.effective.linked_account_id is None:
            return True
        status = await service.get_video(job_id)
        if status.status in ("queued", "running"):
            return False
        if status.input_candidates:
            await request.respond(
                VideoEditor(
                    self._video_recipes.get(job_id, self._video_recipe),
                    candidates=status.input_candidates,
                    submit=self._submit_recipe,
                ),
                audience="personal",
            )
            return True
        if status.status != "succeeded":
            reason = _video_failure_reason(status.error, expired=status.status == "expired")
            await request.respond(
                ui.paragraph(md_tr(t"schematic-video-failure-detail = Video #{job_id}: {reason}")),
                audience="personal",
            )
            return True
        content = await service.open_video_content(job_id)
        interaction = request.interaction
        if interaction is None or interaction.is_expired():
            return True
        if len(content) > interaction.filesize_limit:
            url = f"{service.public_base_url}/v1/schematic-videos/{job_id}/content"
            await request.respond(
                ui.paragraph(
                    md_tr(
                        t"schematic-video-too-large = This video exceeds Discord's attachment limit. Download it while signed in: {url}",
                    )
                ),
                audience="personal",
            )
            return True
        await request.respond(
            (
                ui.paragraph(tr(t"schematic-video-ready = Your schematic video is ready.")),
                ui.media(content, filename=f"build-{self._build_id}-simulation.mp4", key="schematic-video-preview"),
            ),
            audience="personal",
        )
        return True

    async def _choose_conversion_version(self, event: PressEvent[RedstoneSquid]) -> None:
        await pick(
            event,
            "conversion_versions",
            tr(t"schematic-convert-release = Choose conversion release"),
            self._conversion_version_picked,
        )

    async def _conversion_version_picked(self, _event: ActionEvent, item: Suggestion) -> None:
        self._conversion_version = item

    async def _reset_conversion_version(self, _event: ui.PressEvent) -> None:
        self._conversion_version = None

    async def _convert(self, event: ui.SubmitEvent) -> None:
        form = _ConvertForm.from_submission(event)
        await self._convert_output(
            event,
            ConvertRequest(
                target_format=form.format,
                target_version=self._conversion_version.value if self._conversion_version else None,
            ),
        )

    async def _convert_maintenance(self, event: ui.SubmitEvent) -> None:
        form = _ConversionMaintenanceForm.from_submission(event)
        await self._convert_output(event, ConvertRequest(target_format=form.format, target_version=form.data_version))

    async def _convert_output(self, event: ui.PressEvent | ui.SubmitEvent, request: ConvertRequest) -> None:
        source = cast(AppRequest, event.context)
        source.client.command_limits.check(source.user.id, cost=4)
        stored = await self._primary(event, BUILD_SCHEMATIC_DOWNLOAD_PRIVATE)
        if stored is None:
            return
        data, losses = await self._client.current_application().schematics.convert(self._build_id, request)
        file_format = request.target_format
        self._asset = ui.file(data, filename=f"build-{self._build_id}.{WRITABLE_EXTENSIONS[file_format]}")
        loss_summary = summarise_losses(losses)
        self._schematic_result = md_tr(
            t"bot-submission-build-browse-conversion-report = Conversion report: {loss_summary}"
        )
        if SchematicFormat.MCSTRUCTURE in {file_format, stored.analysis.metrics.source_format}:
            warning = tr(
                t"schematic-convert-bedrock = Converting to or from Bedrock can put some blocks in the wrong state. "
                t"Check the levers, repeaters, pistons and chests."
            )
            self._schematic_result = Text.join("\n", (self._schematic_result, warning))


class _ConvertForm(ui.forms.Form):
    title = tr(t"bot-submission-build-browse-convert-schematic = Other format or version")

    format = ui.forms.ChoiceField(
        label=tr(t"bot-submission-build-browse-output-format = Output format"),
        description=tr(
            t"schematic-convert-format-help = litematic for Litematica; schem for WorldEdit; mcstructure for Bedrock."
        ),
        default=SchematicFormat.LITEMATIC,
        options=tuple(
            ui.forms.ChoiceOption(file_format.value, file_format.value, file_format)
            for file_format in WRITABLE_EXTENSIONS
        ),
    )


class _ConversionMaintenanceForm(_ConvertForm):
    title = tr(t"schematic-conversion-maintenance = Conversion maintenance")

    data_version = ui.forms.IntField(
        label=tr(t"schematic-world-format-version = World-format data version"),
        description=tr(
            t"schematic-world-format-help = Minecraft world-format number, such as 3953; this is not a database version ID."
        ),
        minimum=0,
    )


def _video_failure_reason(error: str | None, *, expired: bool) -> ui.TextLike:
    if expired:
        return tr(t"schematic-video-expired = The stored video has expired. Request a new render.")
    match error:
        case "unavailable":
            return tr(
                t"schematic-video-unavailable = Video rendering is unavailable on the worker. Ask an administrator to check the video helper and FFmpeg installation."
            )
        case "timeout":
            return tr(
                t"schematic-video-timeout = Rendering exceeded its time limit. Try a shorter clip or a smaller schematic."
            )
        case "too_large":
            return tr(
                t"schematic-video-too-large-failure = The schematic or output exceeded the rendering limits. Try a smaller schematic or shorter clip."
            )
        case "ambiguous_simulation_input":
            return tr(
                t"schematic-video-no-input = No usable simulation input was selected. Specify a lever or button position, or keep the build static."
            )
        case "invalid":
            return tr(
                t"schematic-video-invalid-failure = The renderer could not process this schematic. Ask an administrator to check the worker logs using this video number."
            )
        case "crashed":
            return tr(
                t"schematic-video-crashed = The rendering process stopped unexpectedly. Ask an administrator to check the worker logs using this video number."
            )
        case _:
            return tr(
                t"schematic-video-internal-failure = Rendering failed. Ask an administrator to check the worker logs using this video number."
            )
