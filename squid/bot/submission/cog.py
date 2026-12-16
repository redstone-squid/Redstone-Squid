"""Discord commands for build search, browsing, editing, and submission."""

import asyncio
from enum import StrEnum
from typing import TYPE_CHECKING, Literal, Self, override

import discord
from discord.ext import commands
from discord.ext.commands import Context, when_mentioned

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.actors import user_install_only
from squid.bot.catalogue.browse import BuildBrowseScreen, BuildCreatorsScreen
from squid.bot.catalogue.build_feedback import BuildReportScreen, BuildVersionsScreen
from squid.bot.catalogue.build_records import BuildRecordsScreen, HistoryScreen
from squid.bot.catalogue.discovery import similar_builds
from squid.bot.catalogue.library import LibraryScreen
from squid.bot.catalogue.report_inbox import ReportInboxScreen
from squid.bot.catalogue.search.contextual import SEARCH, SEARCH_SCOPE_NAME, search_autocomplete, search_into_screen
from squid.bot.catalogue.search.entry import SearchTarget, open_search
from squid.bot.catalogue.search.results import SearchScreen
from squid.bot.i18n import to_locale_str
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.form import open_submission_form, start_variation
from squid.bot.submission.indexing import disable_indexing, enable_indexing, open_indexing_settings
from squid.bot.submission.message_intake import BuildMessageIntake
from squid.bot.submission.ui.attachment_review import (
    AttachmentReview,
    review_attachments,
    warn_if_attachment_archive_unavailable,
)
from squid.bot.submission.ui.category_change import BuildCategoryEditor
from squid.bot.submission.ui.controls import edit_build, recover_build_editor, reopen_revision
from squid.bot.submission.ui.drafts import DraftEditorScreen, DraftRecoveryScreen
from squid.bot.submission.ui.impact import review_impact
from squid.bot.submission.ui.inference import reopen_inference
from squid.bot.submission.ui.lineage import LineageScreen
from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen
from squid.bot.submission.ui.source_preview import preview_build_source
from squid.bot.utils.autocomplete import suggests
from squid.core.builds.domain import DoorOrientationLiteral
from squid.core.builds.domain.models import BuildCategoryLiteral
from squid.core.search.domain import SearchMode
from squid_i18n import md_tr, tr
from squid_ui.ext.discord import Choice, Cog, CommandResult, Group, Option, Request

if TYPE_CHECKING:
    import squid.bot.app


router = AppRoutes()


@router.route("/saved-search/{identifier}")
async def open_saved_search(request: AppRequest, identifier: int) -> BuildBrowseScreen:
    actor = await request.client.actors.resolve(request, refresh=True)
    follows = await request.client.application_for(actor).notifications.subscriptions()
    for follow in follows:
        if follow.id == identifier and follow.search_query:
            return await BuildBrowseScreen.create_search(request, query=follow.search_query)
    raise ScreenUnavailable(tr(t"library-query-gone = That search is no longer saved."))


class SearchModeChoice(StrEnum):
    """User-facing names for search ranking modes."""

    keyword = "keyword"
    smart = "smart"


class BuildCommands[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    """Own build search, browsing, editing, submission, and indexing reminders."""

    # Declare the group and its members together so reloading this module creates
    # a fresh command tree instead of mutating a group owned by an imported base.
    build_group = Group(
        name=to_locale_str(tr(t"command-build-name = build")),
        description=to_locale_str(tr(t"command-build-help = Browse and submit redstone builds")),
    )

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

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=SEARCH.name,
        description=tr(t"command-search-help = Search builds, records, and tags"),
        options={
            "private": Option(
                name=tr(t"catalogue-command-private-name = private"),
                description=tr(
                    t"catalogue-command-private = Only show the results to you, using your title preference."
                ),
            ),
            "scope": Option(
                name=SEARCH_SCOPE_NAME,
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
                autocomplete=suggests("search_sorts"),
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
                autocomplete=search_autocomplete,
            ),
            "target": Option(
                name=SEARCH.target,
                description=tr(
                    t"command-search-target-help = An open editor to add the result to. Leave empty for the latest."
                ),
                autocomplete=SEARCH.target_autocomplete,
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
        target: str | None = None,
        *,
        query: str,
    ) -> BuildBrowseScreen | SearchScreen | None:
        """Search records, builds, patterns, and restrictions using text and field filters."""
        if (
            not private
            and request.interaction is not None
            and await search_into_screen(request, query, target=target, scoped=scope is not None)
        ):
            return None
        interaction = request.interaction
        if interaction is not None and user_install_only(interaction):
            # External apps can only share when both the user and channel allow it.
            private = private is not False
            if interaction.guild_id is not None:
                permissions = interaction.permissions
                can_send = (
                    permissions.send_messages_in_threads
                    if isinstance(interaction.channel, discord.Thread)
                    else permissions.send_messages
                )
                private = private or not (permissions.use_external_apps and can_send)
        await request.defer("private" if private else "public")
        return await open_search(
            request,
            scope=scope,
            sort=sort,
            mode=SearchMode.LEXICAL if mode is SearchModeChoice.keyword else SearchMode.SEMANTIC,
            query=query,
        )

    @sd.command(
        name=tr(t"command-random-name = random"),
        description=tr(t"command-random-help = Pick a random approved build"),
        options={
            "query": Option(
                name=tr(t"command-search-query-name = query"),
                description=tr(t"command-random-query = Limit the draw with search filters"),
                autocomplete=suggests("search_query"),
            )
        },
        defer="private",
    )
    async def random_build(self, request: Request[Self, BotT], query: str = "") -> CommandResult:
        build_id = await request.client.current_application().build_queries.pick(query=query)
        if build_id is None:
            return ui.status(tr(t"random-empty = No approved builds match that search."))
        return await BuildBrowseScreen.open_detail(request, build_id=build_id)

    @sd.command(
        name=tr(t"command-daily-name = daily"),
        description=tr(t"command-daily-help = See today's featured build"),
        defer="public",
    )
    async def daily_build(self, request: Request[Self, BotT]) -> CommandResult:
        build_id = await request.client.current_application().build_queries.pick(daily=True)
        if build_id is None:
            return ui.status(tr(t"daily-empty = No approved builds yet."))
        return await BuildBrowseScreen.open_detail(request, build_id=build_id)

    @build_group.command(
        name=tr(t"command-build-saved-name = saved"),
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

    @build_group.command(
        name=tr(t"command-build-issues-name = issues"),
        description=tr(t"command-build-issues-help = Review unresolved build attachments"),
        defer="private",
    )
    async def attachment_issues(self, request: Request[Self, BotT]) -> AttachmentReview:
        return await AttachmentReview.open(request)

    @build_group.command(
        name=tr(t"command-build-browse-name = browse"),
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
        await request.defer("private" if private else "public")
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
                autocomplete=suggests("search_query"),
            )
        },
    )
    async def records_workspace(self, request: Request[Self, BotT], query: str | None = None) -> BuildBrowseScreen:
        """Open the shared catalogue on the records tab."""
        await request.defer("private" if user_install_only(request.interaction) else "public")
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
                autocomplete=suggests("search_query"),
            ),
        },
    )
    async def fastest_records(self, request: Request[Self, BotT], query: str = "") -> BuildBrowseScreen:
        await request.defer("private" if user_install_only(request.interaction) else "public")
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
                autocomplete=suggests("search_query"),
            ),
        },
    )
    async def smallest_records(self, request: Request[Self, BotT], query: str = "") -> BuildBrowseScreen:
        await request.defer("private" if user_install_only(request.interaction) else "public")
        return await BuildBrowseScreen.create_search(request, query=f"smallest {query}".rstrip(), records=True)

    @Cog.listener("on_command_error")
    async def mention_fallback_search(self, ctx: Context[BotT], exception: commands.CommandError, /) -> None:  # type: ignore[override]
        """Search when the bot is mentioned without a command."""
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
        await request.respond(await open_search(request, query=trimmed_content), audience="public")

    @build_group.command(
        name=tr(t"command-build-submit-name = submit"),
        defer="private",
        description=tr(
            t"command-build-submit-help = Submit a build. Every option is optional; fill in the rest in the form that opens."
        ),
        options={
            "category": Option(
                name=tr(t"command-build-submit-category-name = kind"),
                description=tr(t"submit-category-help = The kind of build to submit."),
                choices=[
                    Choice("Door", tr(t"command-build-submit-choice-category-door = Door")),
                    Choice("Extender", tr(t"command-build-submit-choice-category-extender = Extender")),
                    Choice("Utility", tr(t"command-build-submit-choice-category-utility = Utility")),
                    Choice("Entrance", tr(t"command-build-submit-choice-category-entrance = Entrance")),
                    Choice("Other", tr(t"command-build-submit-choice-category-other = Other")),
                ],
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
    ) -> None:
        """Open a retained draft with the supplied form values and attachments."""
        form = await open_submission_form(
            request,
            category=category,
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
        if form is not None:
            await request.respond(form)

    @build_group.command(
        name=tr(t"command-build-reports-name = reports"),
        description=tr(t"command-build-reports-help = Work through members' reports about published builds."),
        defer="private",
    )
    async def reports(self, request: Request[Self, BotT]) -> ReportInboxScreen:
        """Open the report inbox at the oldest open report."""
        return await ReportInboxScreen.open(request)

    @build_group.command(
        name=tr(t"command-build-category-name = change-category"),
        description=tr(t"command-build-category-help = Change the kind of a saved build."),
        defer="private",
        options={
            "build_id": Option(
                name=tr(t"command-build-browse-build-id-name = id"),
                description=tr(t"command-build-category-id = Build whose kind you want to change."),
                autocomplete=suggests("builds"),
            ),
        },
    )
    async def change_category(self, request: Request[Self, BotT], build_id: int) -> BuildCategoryEditor:
        """Open a private moderator preview for a category change."""
        return await BuildCategoryEditor.open(request, build_id=build_id)

    @build_group.command(
        name=tr(t"command-build-report-compatibility-name = report-compatibility"),
        description=tr(
            t"command-build-report-compatibility-help = Record whether a build works on a Minecraft release."
        ),
        defer="private",
        options={
            "build_id": Option(
                name=tr(t"command-build-browse-build-id-name = id"),
                description=tr(t"command-build-report-compatibility-build = Build to report on."),
                autocomplete=suggests("builds"),
            ),
            "version": Option(
                name=tr(t"command-build-report-compatibility-version-name = version"),
                description=tr(t"command-build-report-compatibility-version = Exact Minecraft release."),
                autocomplete=suggests("approved_source_versions"),
            ),
            "result": Option(
                name=tr(t"command-build-report-compatibility-result-name = result"),
                description=tr(t"command-build-report-compatibility-result = Whether the build works on that release."),
                choices=[
                    Choice("works", tr(t"build-compatibility-works = Works")),
                    Choice("fails", tr(t"build-compatibility-fails = Does not work")),
                ],
            ),
        },
    )
    async def report_compatibility(
        self, request: Request[Self, BotT], build_id: int, version: str, result: Literal["works", "fails"]
    ) -> None:
        actor = await request.client.actors.resolve(request, refresh=True)
        counted = await request.client.application_for(actor).build_compatibility.report(
            build_id, version, compatible=result == "works"
        )
        if counted:
            await request.respond(ui.status(tr(t"build-compatibility-report-saved = Compatibility report saved.")))
        else:
            await request.respond(
                ui.status(
                    tr(
                        t"build-compatibility-report-pending = Thanks! Your result shows once a maintainer "
                        t"or moderator confirms it."
                    )
                )
            )

    @build_group.command(
        name=tr(t"command-build-drafts-name = drafts"),
        defer="private",
        description=tr(t"command-build-drafts-help = Reopen saved drafts, or browse the staff correction inbox."),
        options={
            "inbox": Option(
                name=tr(t"command-build-drafts-inbox-name = inbox"),
                description=tr(
                    t"command-build-drafts-inbox-help = Show drafts waiting for staff correction instead of your own."
                ),
            )
        },
    )
    async def saved_drafts(self, request: Request[Self, BotT], *, inbox: bool = False) -> CommandResult:
        """Reopen saved drafts, or browse the staff correction inbox."""
        return await SavedDraftsScreen.open_drafts(request, inbox=inbox)


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    """Load search and build commands."""
    await asyncio.to_thread(warn_if_attachment_archive_unavailable)
    await bot.add_cog(BuildCommands(bot))
    bot.ui_router.mount(
        __name__,
        LibraryScreen.for_build,
        open_saved_search,
        similar_builds,
        HistoryScreen.open,
        BuildRecordsScreen.open,
        review_impact,
        start_variation,
        LineageScreen.open_detail,
        BuildBrowseScreen.open_index,
        BuildBrowseScreen.open_detail,
        BuildBrowseScreen.open_creator_builds,
        BuildCreatorsScreen.open,
        BuildReportScreen.open,
        BuildVersionsScreen.open,
        BuildCategoryEditor.open,
        ReportInboxScreen.open,
        open_indexing_settings,
        enable_indexing,
        disable_indexing,
        review_attachments,
        preview_build_source,
        edit_build,
        recover_build_editor,
        reopen_revision,
        DraftEditorScreen.open_draft,
        DraftRecoveryScreen.open,
        reopen_inference,
        SavedDraftsScreen.open_drafts,
    )


async def teardown(bot: squid.bot.app.RedstoneSquid) -> None:
    bot.ui_router.unmount(__name__)
