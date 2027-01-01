"""Discord commands for build search, browsing, editing, and submission."""

import asyncio
import re
from collections.abc import Mapping, Sequence
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Any, Self, override

import discord
from discord.ext import commands
from discord.ext.commands import Context, when_mentioned

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.actors import installation_audience, user_install_only
from squid.bot.catalogue.browse import BuildBrowseScreen, BuildCreatorsScreen
from squid.bot.catalogue.build_feedback import BuildReportScreen, BuildVersionsScreen
from squid.bot.catalogue.build_label import build_label
from squid.bot.catalogue.build_records import BuildRecordsScreen, HistoryScreen
from squid.bot.catalogue.discovery import similar_builds
from squid.bot.catalogue.library import LibraryScreen, open_saved_search
from squid.bot.catalogue.save_build import SaveBuildScreen
from squid.bot.catalogue.search.entry import SearchTarget, open_search, search_target_context
from squid.bot.catalogue.search.results import SearchScreen
from squid.bot.errors import handle_context_error
from squid.bot.i18n import to_locale_str
from squid.bot.message_actions import MessageAction
from squid.bot.routes import AppRequest, ScreenUnavailable
from squid.bot.submission.form import BuildKindScreen, open_submission_form, start_split, start_variation
from squid.bot.submission.message_intake import BuildMessageIntake
from squid.bot.submission.ui.attachment_review import (
    review_attachments,
    warn_if_attachment_archive_unavailable,
)
from squid.bot.submission.ui.category_change import BuildCategoryEditor
from squid.bot.submission.ui.controls import edit_build, reopen_revision
from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
from squid.bot.submission.ui.impact import review_impact, vote_impact
from squid.bot.submission.ui.inference import reopen_inference
from squid.bot.submission.ui.lineage import LineageScreen
from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen
from squid.bot.submission.ui.source_preview import preview_build_source
from squid.bot.ui import truncate_display_text
from squid.bot.utils.autocomplete import suggests
from squid.core.builds.domain import BuildStatus, DoorOrientation
from squid.core.builds.domain.models import BuildKind
from squid.core.search.domain import SearchMode, SearchScope
from squid.core.vocabulary import BUILD_KINDS
from squid_i18n import md_tr, tr
from squid_ui.ext.discord import Choice, Cog, CommandResult, Deferral, Option, PressEvent, Request

if TYPE_CHECKING:
    import squid.bot.app
    from squid.bot.app import RedstoneSquid


class SearchModeChoice(StrEnum):
    """User-facing names for search ranking modes."""

    keyword = "keyword"
    smart = "smart"


def _search_audience(request: Request[Any, Any], options: Mapping[str, object]) -> Deferral:
    """A user-installed app can share results only with explicit consent and channel permission."""
    interaction = request.interaction
    private = options.get("private")
    if interaction is None or not user_install_only(interaction):
        return "private" if private else "public"
    if private is not False:
        return "private"
    if interaction.guild_id is None:
        return "public"
    permissions = interaction.permissions
    can_send = (
        permissions.send_messages_in_threads
        if isinstance(interaction.channel, discord.Thread)
        else permissions.send_messages
    )
    return "public" if permissions.use_external_apps and can_send else "private"


class BuildCommands[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    """Own build search, browsing, editing, submission, and indexing reminders."""

    def __init__(self, bot: BotT):
        super().__init__(bot)
        self.intake = BuildMessageIntake(bot)

    @override
    async def cog_unload(self) -> None:
        await self.intake.close()

    @Cog.listener(name="on_message")
    async def infer_build_from_message(self, message: discord.Message) -> None:
        """Process eligible build-log messages under the cog's lifetime."""
        await self.intake.infer_build_from_message(message)

    @sd.context_menu(name=to_locale_str(tr(t"command-recalculate-build-name = Scan Build Message")), defer="private")
    async def recalc_context_menu(self, request: Request[Self, BotT], message: discord.Message) -> CommandResult:
        """Review corrections inferred from the selected build-log message."""
        return await self.intake.recalculate(request, message)

    async def message_actions(self, request: AppRequest, message: discord.Message) -> Sequence[MessageAction]:
        """Offer the builds this message is about, and a scan when it is in a build log."""
        application = self.bot.application_for(await self.bot.actors.resolve(request))
        build_ids = [*await application.builds.list_ids_for_source_message(message.id)]
        post = await application.posts.resolve(message.id)
        if post is not None and post.resource_kind == "build":
            build_ids.append(int(post.resource_key))
        actions: list[MessageAction] = []
        for build_id in dict.fromkeys(build_ids):
            build = await application.builds.get(build_id)
            if build is None:
                continue
            name = truncate_display_text(build_label(build).resolve(), 60)
            approved = build.submission_status is BuildStatus.APPROVED
            actions.append(
                ui.action(
                    tr(t"message-actions-view-build = View {name}")
                    if approved
                    else tr(t"message-actions-edit-build = Edit {name}"),
                    (BuildBrowseScreen.open_detail if approved else edit_build).bind(build_id=build_id),
                    in_place=True,
                )
            )
        if await self.intake.can_recalculate(request, message):
            scan = tr(t"command-recalculate-build-name = Scan Build Message")
            actions.append(ui.action(scan, partial(self._scan_pressed, message)))
        return actions

    async def _scan_pressed(self, message: discord.Message, event: PressEvent[RedstoneSquid]) -> None:
        await event.context.respond(await self.intake.recalculate(event.context, message), audience="personal")

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-search-name = search"),
        defer=_search_audience,
        description=tr(t"command-search-help = Search builds, records, and tags"),
        options={
            "private": Option(
                name=tr(t"catalogue-command-private-name = private"),
                description=tr(
                    t"catalogue-command-private = Only show the results to you, using your title preference."
                ),
            ),
            "scope": Option(
                name=tr(t"command-search-scope-name = scope"),
                description=tr(
                    t"build-search-target-types-help = What to look through: records, builds, patterns, restrictions, or all."
                ),
                choices=[
                    Choice("records", tr(t"command-search-choice-scope-records = records")),
                    Choice("builds", tr(t"command-search-choice-scope-builds = builds")),
                    Choice("patterns", tr(t"command-search-choice-scope-patterns = patterns")),
                    Choice("restrictions", tr(t"command-search-choice-scope-restrictions = restrictions")),
                    Choice("everything", tr(t"command-search-choice-scope-everything = everything")),
                ],
            ),
            "sort": Option(
                name=tr(t"command-search-sort-name = sort"),
                description=tr(t"build-search-sort-help = Order results by a field, ascending or descending."),
                autocomplete=suggests("search_sorts", context=search_target_context),
            ),
            "mode": Option(
                name=tr(t"command-search-mode-name = mode"),
                description=tr(
                    t"build-search-matching-mode-help = Use keyword matching or smart meaning-based matching."
                ),
                choices=[
                    Choice("keyword", tr(t"command-search-choice-mode-keyword = keyword")),
                    Choice("smart", tr(t"command-search-choice-mode-smart = smart")),
                ],
            ),
            "query": Option(
                name=tr(t"command-search-query-name = query"),
                description=md_tr(t"build-search-query-help = Search text and filters, e.g. `width:5`."),
                autocomplete=suggests("search_query", context=search_target_context),
            ),
        },
    )
    async def search_records(
        self,
        request: Request[Self, BotT],
        scope: SearchTarget | None = None,
        sort: str | None = None,
        mode: SearchModeChoice = SearchModeChoice.keyword,
        private: bool | None = None,
        *,
        query: str,
    ) -> BuildBrowseScreen | SearchScreen | None:
        """Search records, builds, patterns, and restrictions using text and field filters."""
        return await open_search(
            request,
            scope=scope,
            sort=sort,
            mode=SearchMode.LEXICAL if mode is SearchModeChoice.keyword else SearchMode.SEMANTIC,
            query=query,
        )

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-random-name = random"),
        description=tr(t"command-random-help = Pick a random approved build"),
        options={
            "query": Option(
                name=tr(t"command-search-query-name = query"),
                description=tr(t"command-random-query = Limit the draw with search filters"),
                autocomplete=suggests("search_query", context=lambda _: {"scope": SearchScope.BUILDS}),
            )
        },
        defer="private",
    )
    async def random_build(self, request: Request[Self, BotT], query: str = "") -> CommandResult:
        build_id = await request.client.current_application().build_queries.pick(query=query)
        if build_id is None:
            return ui.status(tr(t"random-empty = No approved builds match that search."))
        return await BuildBrowseScreen.open_detail(request, build_id=build_id)

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-daily-name = daily"),
        description=tr(t"command-daily-help = See today's featured build"),
        defer=installation_audience,
    )
    async def daily_build(self, request: Request[Self, BotT]) -> CommandResult:
        build_id = await request.client.current_application().build_queries.pick(daily=True)
        if build_id is None:
            return ui.status(tr(t"daily-empty = No approved builds yet."))
        return await BuildBrowseScreen.open_detail(request, build_id=build_id)

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-saved-name = saved"),
        description=tr(t"command-build-saved-help = Open bookmarks or a collection"),
        options={
            "collection": Option(
                name=tr(t"command-build-collection = collection"),
                description=tr(t"command-build-collection-help = Collection link or ID"),
            )
        },
        defer="private",
    )
    async def saved_builds(self, request: Request[Self, BotT], collection: str | None = None) -> LibraryScreen:
        return await LibraryScreen.open(request, collection=collection)

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-builds-name = builds"),
        defer=installation_audience,
        description=tr(t"command-build-browse-help = Browse builds and the records they hold."),
        options={
            "private": Option(
                name=tr(t"catalogue-command-private-name = private"),
                description=tr(
                    t"catalogue-command-private = Only show the results to you, using your title preference."
                ),
            ),
            "build_id": Option(
                name=tr(t"command-build-browse-build-id-name = id"),
                description=tr(t"bot-submission-search-open-this-build-directly = Open this build directly."),
                autocomplete=suggests("builds"),
            ),
        },
    )
    async def browse_builds(
        self, request: Request[Self, BotT], build_id: int | None = None, private: bool = False
    ) -> CommandResult:
        """Browse builds and the records they hold."""
        if build_id is None:
            return await BuildBrowseScreen.open_index(request)
        return await BuildBrowseScreen.open_detail(request, build_id=build_id)

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-records-name = records"),
        description=tr(t"command-records-browse-help = Browse records and the builds that hold them"),
        options={
            "query": Option(
                name=tr(t"command-records-query-name = query"),
                description=tr(
                    t"record-search-query-help = Name, keywords, or filters, e.g. kind:door criterion:smallest."
                ),
                autocomplete=suggests("search_query", context=lambda _: {"scope": SearchScope.RECORDS}),
            )
        },
        defer=installation_audience,
    )
    async def records_workspace(self, request: Request[Self, BotT], query: str | None = None) -> BuildBrowseScreen:
        """Open the shared catalogue on the records tab."""
        if query is not None:
            return await BuildBrowseScreen.create_search(request, query=query, records=True)
        return await BuildBrowseScreen.create(request, initial_records=True)

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-fastest-name = fastest"),
        description=tr(t"command-fastest-help = Browse fastest records and the builds that hold them"),
        options={
            "query": Option(
                name=tr(t"command-records-query-name = query"),
                description=tr(t"command-fastest-query-help = Search text or filters, e.g. observerless 3x3."),
                autocomplete=suggests("search_query", context=lambda _: {"scope": SearchScope.RECORDS}),
            ),
        },
        defer=installation_audience,
    )
    async def fastest_records(self, request: Request[Self, BotT], query: str = "") -> BuildBrowseScreen:
        return await BuildBrowseScreen.create_search(request, query=f"fastest {query}".rstrip(), records=True)

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-smallest-name = smallest"),
        description=tr(t"command-smallest-help = Browse smallest records and the builds that hold them"),
        options={
            "query": Option(
                name=tr(t"command-records-query-name = query"),
                description=tr(t"command-smallest-query-help = Search text or filters, e.g. observerless 3x3."),
                autocomplete=suggests("search_query", context=lambda _: {"scope": SearchScope.RECORDS}),
            ),
        },
        defer=installation_audience,
    )
    async def smallest_records(self, request: Request[Self, BotT], query: str = "") -> BuildBrowseScreen:
        return await BuildBrowseScreen.create_search(request, query=f"smallest {query}".rstrip(), records=True)

    @Cog.listener("on_command_error")
    async def mention_fallback_search(self, ctx: Context[BotT], exception: commands.CommandError, /) -> None:  # type: ignore[override]
        """Open the build when the bot is mentioned with its ID, such as `1234` or `#1234`, or search for other text."""
        if not isinstance(exception, commands.CommandNotFound) or ctx.command is not None:
            return
        content = ctx.message.content
        for mention in when_mentioned(ctx.bot, ctx.message):
            if content.startswith(mention):
                trimmed_content = content[len(mention) :].strip()
                break
        else:
            return
        assert trimmed_content != "", "Trimmed content should not be empty."
        request = await self.ui.request(ctx)
        await request.defer("public")
        try:
            # A longer number cannot be a build ID, and may not fit the database column.
            if build_id := re.fullmatch(r"#?([0-9]{1,9})", trimmed_content):
                screen = await BuildBrowseScreen.create_detail(request, int(build_id[1]))
            else:
                screen = await open_search(request, query=trimmed_content)
            await request.respond(screen, audience="public")
        except ScreenUnavailable as error:
            await request.respond(ui.status(error.message), audience="public")
        except Exception as error:
            # discord.py only logs a listener's exception.
            await handle_context_error(ctx, error, trigger="mention search")

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-submit-name = submit"),
        defer="private",
        description=tr(
            t"command-build-submit-help = Submit a build. Every option is optional; fill in the rest in the form that opens."
        ),
        options={
            "category": Option(
                name=tr(t"command-build-submit-category-name = kind"),
                description=tr(t"submit-category-help = The kind of build to submit."),
                choices=[Choice(kind.value, label) for kind, label in BUILD_KINDS.items()],
            ),
            "name": Option(
                name=tr(t"command-build-submit-name-name = name"),
                description=tr(t"submit-name-help = An optional name for the build."),
            ),
            "door_size": Option(
                name=tr(t"command-build-submit-door-size-name = opening_size"),
                description=md_tr(
                    t"submit-door-dimensions-help = Door size as width x height x depth, e.g. `2x2x1`. Depth is optional.",
                ),
            ),
            "door_type": Option(
                name=tr(t"command-build-submit-door-type-name = orientation"),
                description=tr(t"bot-submission-submit-door-skydoor-or-trapdoor = Door, skydoor, or trapdoor."),
                choices=[
                    Choice("Door", tr(t"command-build-submit-choice-door-type-door = Door")),
                    Choice("Skydoor", tr(t"command-build-submit-choice-door-type-skydoor = Skydoor")),
                    Choice("Trapdoor", tr(t"command-build-submit-choice-door-type-trapdoor = Trapdoor")),
                ],
            ),
            "build_size": Option(
                name=tr(t"command-build-submit-build-size-name = build_dimensions"),
                description=md_tr(
                    t"bot-submission-submit-the-whole-build-e-g-x-x = Build dimensions as width x height x depth, e.g. `5x7x4`.",
                ),
            ),
            "creators": Option(
                name=tr(t"command-build-submit-creators-name = creators"),
                description=tr(
                    t"submit-credit-reference-prompt = Credits, comma separated: Name, discord:@user, java:IGN, bedrock:Name."
                ),
                autocomplete=suggests("creators", multi=True),
            ),
            "versions": Option(
                name=tr(t"command-build-submit-versions-name = versions"),
                description=md_tr(
                    t"submit-confirmed-version-prompt = Minecraft edition or release, e.g. Bedrock or Java 1.21.4.",
                ),
                autocomplete=suggests("approved_source_versions"),
            ),
            "patterns": Option(
                name=tr(t"command-build-submit-patterns-name = patterns"),
                description=md_tr(
                    t"submit-pattern-type-examples-help = Patterns, comma separated, e.g. `full lamp, funnel`.",
                ),
                autocomplete=suggests("approved_patterns", multi=True),
            ),
            "restrictions": Option(
                name=tr(t"command-build-submit-restrictions-name = restrictions"),
                description=md_tr(
                    t"submit-comma-separated-examples-help = Restrictions, comma separated, e.g. `seamless, observerless`.",
                ),
                autocomplete=suggests("approved_restrictions", multi=True),
            ),
            "description": Option(
                name=tr(t"command-build-submit-description-name = description"),
                description=tr(t"submit-staff-notes-prompt = A short description of the build."),
            ),
            "file": Option(
                name=tr(t"command-build-submit-file-name = file"),
                description=tr(t"submit-attachment-types-help = Your schematic, an image, or a video."),
            ),
            "file_2": Option(
                name=tr(t"command-build-submit-file-2-name = file_2"),
                description=tr(t"submit-another-attachment-help = Another schematic, image, or video."),
            ),
            "file_3": Option(
                name=tr(t"command-build-submit-file-3-name = file_3"),
                description=tr(t"submit-another-attachment-help = Another schematic, image, or video."),
            ),
            "file_4": Option(
                name=tr(t"command-build-submit-file-4-name = file_4"),
                description=tr(t"submit-another-attachment-help = Another schematic, image, or video."),
            ),
        },
    )
    async def submit_form(
        self,
        request: Request[Self, BotT],
        *,
        category: str | None = None,
        name: str | None = None,
        door_size: str | None = None,
        door_type: DoorOrientation | None = None,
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
    ) -> None:
        """Open a retained draft with the supplied form values and attachments."""
        open_form = partial(
            open_submission_form,
            name=name,
            door_size=door_size,
            door_type=door_type,
            build_size=build_size,
            creators=creators,
            versions=versions,
            patterns=patterns,
            restrictions=restrictions,
            description=description,
            file=file,
            file_2=file_2,
            file_3=file_3,
            file_4=file_4,
        )
        if category is None and (door_size is not None or door_type is not None):
            category = BuildKind.DOOR
        if category is not None:
            await request.respond(await open_form(request, BuildKind(category)))
        else:
            await request.respond(
                BuildKindScreen(
                    open_form, tuple(BUILD_KINDS) if patterns is None else (BuildKind.DOOR, BuildKind.EXTENDER)
                )
            )


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    """Load search and build commands."""
    await asyncio.to_thread(warn_if_attachment_archive_unavailable)
    await bot.add_cog(BuildCommands(bot))
    bot.ui_router.mount(
        __name__,
        SaveBuildScreen.open,
        open_saved_search,
        LibraryScreen.open_index,
        similar_builds,
        HistoryScreen.open,
        BuildRecordsScreen.open,
        review_impact,
        vote_impact,
        start_split,
        start_variation,
        LineageScreen.open,
        BuildBrowseScreen.open_index,
        BuildBrowseScreen.open_detail,
        BuildBrowseScreen.open_position,
        BuildBrowseScreen.open_creator_builds,
        BuildCreatorsScreen.open,
        BuildReportScreen.open,
        BuildVersionsScreen.open,
        BuildCategoryEditor.open,
        review_attachments,
        preview_build_source,
        edit_build,
        reopen_revision,
        DraftEditorScreen.open,
        reopen_inference,
        SavedDraftsScreen.open,
    )


async def teardown(bot: squid.bot.app.RedstoneSquid) -> None:
    bot.ui_router.unmount(__name__)
