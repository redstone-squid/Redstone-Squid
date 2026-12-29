"""Discord transport boundary for opening build-edit screens."""

from functools import partial
from typing import TYPE_CHECKING, Any
from uuid import UUID

from squid.bot.actors import command_session
from squid.bot.submission.build_card import BuildCard
from squid.bot.submission.ui.build_edit import BuildEditScreen, BuildEditWorkspace
from squid.bot.ui import error_node, tr
from squid.core.actors import Actor
from squid.core.builds.domain import EditAccess
from squid.core.builds.form import ChoiceOption
from squid.core.builds.models import Build
from squid.core.concurrency import run_all
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_RECLASSIFY
from squid_ui.ext.discord import Presented, Request, SessionKey

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


async def prepare_build_editor(
    request: Request[Any, RedstoneSquid],
    build: Build,
    *,
    session: UUID | None = None,
) -> BuildEditScreen:
    """Construct an editor and its callbacks without presenting or authorizing it yet.

    show_build_editor checks access before presentation. Moderators can edit attribution.
    """
    session = session or command_session.get()
    client = request.client
    prepared: BuildEditScreen | None = None

    async def actor() -> Actor:
        return await request.client.actors.bind_request_actor(request, session, f"build:{build.id}")

    async def access(current: Build) -> EditAccess:
        current_actor = await actor()
        may_edit_any = (
            await client.current_application().permissions.check(current_actor, BUILD_SUBMISSION_EDIT)
        ).allowed
        return current.edit_access(current_actor.linked_account_id, may_edit_any=may_edit_any)

    # Resolving the actor fetches the member from Discord, so resolve it once to open the editor.
    opener_actor = await actor()
    opener = client.application_for(opener_actor)
    allowed = (
        await opener.permissions.check(opener_actor, BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_RECLASSIFY)
    ).allowed_nodes
    is_moderator = BUILD_SUBMISSION_EDIT.name in allowed
    # The editor keeps the scope it opened with; losing full access closes it rather than narrowing it.
    scope = build.edit_access(opener_actor.linked_account_id, may_edit_any=is_moderator)

    async def authorize() -> bool:
        current = await access(build if prepared is None else prepared.build)
        return scope is not EditAccess.NONE and current in {scope, EditAccess.FULL}

    def render_build(current: Build) -> BuildCard:
        return BuildCard.for_invocation(client, current)

    async def refresh_posts(build_id: int) -> None:
        await client.refresh_posts("build", str(build_id))

    manifest = await opener.submission_forms.edit_manifest(locale=None)
    category = build.category.value.lower()

    async def load_options(source: str) -> tuple[ChoiceOption, ...]:
        forms = client.application_for(await actor()).submission_forms
        return (await forms.options(source, category, locale=None)).options

    # Load every catalogue now: the restriction and pattern catalogues decide which of the build's
    # names are resolved, and the others label its saved answers in the overview.
    sources = sorted({field.option_source for field in manifest.fields_for(category) if field.option_source})
    option_sets = await run_all(
        [partial(opener.submission_forms.options, source, category, locale=None) for source in sources]
    )
    workspace = BuildEditWorkspace(
        build,
        manifest,
        {loaded.source: loaded.options for loaded in option_sets},
        load_options=load_options,
        is_moderator=is_moderator,
    )
    # Staff debugging someone's account shouldn't leave changes in it.
    keeps_edits = session is None and opener_actor.linked_account_id is not None and scope is not EditAccess.NONE
    staged_edits = opener.staged_build_edits if keeps_edits else None
    prepared = BuildEditScreen(
        workspace,
        build,
        client,
        authorize=authorize,
        actor=actor,
        render_build=render_build,
        refresh_posts=refresh_posts,
        changes=client.topic_bus.topic("build", str(build.id)),
        unsaved=None if staged_edits is None else await staged_edits.get(build.id),
        staged_edits=staged_edits,
        session_id=session,
        can_reclassify=BUILD_SUBMISSION_RECLASSIFY.name in allowed,
    )
    return prepared


async def show_build_editor(request: Request[Any, RedstoneSquid], screen: BuildEditScreen) -> BuildEditScreen | None:
    """Authorize and show a prepared editor under its user/build key."""
    if not await screen.may_edit():
        await request.respond(
            error_node(
                tr(t"bot-submission-ui-opening-cannot-edit-this-build = Cannot edit this build"),
                tr(
                    t"build-editor-edit-access-required = Only the "
                    t"build's submitter or a trusted staff member can edit it."
                ),
            ),
            audience="personal",
        )
        return None
    identity = (request.invoker.id, screen.build.id)
    key = SessionKey.custom(
        "build-edit", identity if screen.session_id is None else (*identity, str(screen.session_id))
    )
    outcome = await request.respond(screen, session_key=key)
    return screen if isinstance(outcome, Presented) else None


async def open_build_editor(
    request: Request[Any, RedstoneSquid],
    build: Build,
    *,
    session: UUID | None = None,
) -> BuildEditScreen | None:
    """Prepare and show a build editor in one call."""
    return await show_build_editor(
        request,
        await prepare_build_editor(request, build, session=session),
    )


__all__ = ["open_build_editor", "prepare_build_editor", "show_build_editor"]
