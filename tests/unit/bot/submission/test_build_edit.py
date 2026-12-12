"""Editing a saved build through the build form's sections, staged until the user applies them."""

from inspect import unwrap
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock, patch

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.search.contextual import ContextualSearches, search_autocomplete
from squid.bot.submission.cog import BuildCommands
from squid.bot.submission.ui.build_edit import BuildEditScreen
from squid.bot.submission.ui.expandable_size import ExpansionScreen
from squid.bot.submission.ui.sections import SectionEditorScreen
from squid.bot.utils.autocomplete import BotInteraction
from squid.core.actors import AnonymousActor
from squid.core.builds.application import BuildService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.expandable_size import AdjustableAxis, read_axis
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.form import ChoiceOption
from squid.core.builds.models import Build, Door
from squid.core.suggestions.application import SuggestionRegistry, SuggestionService, SuggestionSource
from squid.core.suggestions.infrastructure.providers import StaticProvider
from squid_reactivity import transaction
from squid_ui.ext.discord.testing import InteractionHarness, assert_within_limits, commit_render, payload_texts, stage
from squid_ui.testing import press_event, texts
from tests.support.build_edit_runner import BuildEditRecorder, build_edit_actor, edit_workspace
from tests.support.discord import FakeClient, make_command_interaction, serve
from tests.support.services import bot_application


def editor(build: Build, *, showcase_only: bool = False) -> BuildEditScreen:
    return BuildEditScreen(
        build,
        FakeClient.serving(
            bot_application(builds=cast(BuildService, AsyncMock(spec=BuildService)), edits=BuildEditRecorder())
        ),
        edit_workspace(build, showcase_only=showcase_only),
        actor=build_edit_actor,
        authorize=AsyncMock(return_value=True),
        render_build=Mock(return_value=sl.paragraph("Preview")),
        refresh_posts=AsyncMock(),
    )


def rendered(screen: BuildEditScreen) -> str:
    return "\n".join(texts(screen.render()))


def _door(**values: Any) -> Door:
    if "creators_ign" in values:
        values["credits"] = name_credits(values.pop("creators_ign"), legacy=True)
    return Door(id=1, submission_status=BuildStatus.APPROVED, submitter_account_id=1, **values)


async def test_import_verification_is_a_one_way_build_edit() -> None:
    build = _door(ai_generated=True)
    workspace = editor(build).workspace
    section = next(section for section in workspace.sections if any(f.id == "details_verified" for f in section.fields))
    child = SectionEditorScreen(workspace, section.id)
    assert "I've verified all the build details" in _payload(child)
    assert "details_verified" not in workspace.changes()

    with transaction() as tx:
        await workspace.save_values(tx, {"details_verified": True})
    assert build.ai_generated
    assert workspace.changes() == {"details_verified": True}
    build.ai_generated = False

    workspace.reset(build)
    assert "details_verified" not in {field.id for field in workspace.fields}
    with transaction() as tx:
        await workspace.save_values(tx, {"details_verified": False})
    assert "details_verified" not in workspace.changes()


async def test_changes_stay_staged_and_undo_steps_back_through_them() -> None:
    build = _door(description="1.20")
    workspace = editor(build).workspace
    assert workspace.answers["description"] == "1.20"

    with transaction() as tx:
        await workspace.save_values(tx, {"description": "1.21"})
    with transaction() as tx:
        await workspace.save_values(tx, {"credits": [credit.to_json() for credit in name_credits(["Alice", "Bob"])]})

    assert workspace.changes() == {
        "description": "1.21",
        "credits": [credit.to_json() for credit in name_credits(["Alice", "Bob"])],
    }
    assert build.description == "1.20"
    assert build.creators_ign == []
    assert workspace.answers["credits"] == [credit.to_json() for credit in name_credits(["Alice", "Bob"])]
    await workspace.history.undo()
    assert workspace.changes() == {"description": "1.21"}
    assert workspace.answers["credits"] == []
    assert workspace.answers["description"] == "1.21"


@pytest.mark.parametrize("registered", [True, False])
@pytest.mark.usefixtures("discord_screen_context")
async def test_search_patterns_hands_off_to_the_command_and_stages_an_undoable_result(registered: bool) -> None:
    build = _door(patterns=["Regular"])
    screen = editor(build)
    sources = SuggestionRegistry.of(
        (
            SuggestionSource("approved_patterns", StaticProvider.labelled((("full_lamp", "Full Lamp"),))),
            SuggestionSource("search_query", StaticProvider.of(("width:",))),
        )
    )
    async with stage(screen) as ui:
        client = ui.interaction.client
        client.contextual_searches = ContextualSearches()
        serve(client, SimpleNamespace(suggestions=SuggestionService(sources, actor=AnonymousActor())))
        registration = SimpleNamespace(name="search", type=discord.AppCommandType.chat_input, mention="</search:2>")
        commands = [registration] if registered else []
        command = "</search:2>" if registered else "`/search`"
        with patch.object(client.tree, "fetch_commands", new=AsyncMock(return_value=commands)):
            launch = await ui.press("search-patterns")
        assert launch.deferrals[0].kwargs["ephemeral"] is True
        prompt = launch.edits[0].kwargs["content"]
        assert prompt.endswith(f"Use {command} here within two minutes. Leave `scope` empty.")
        assert prompt.count("/search") == 1

        autocomplete = make_command_interaction(client, name="search", user_id=1, channel_id=5, autocomplete=True)
        (pattern,) = await search_autocomplete(cast(BotInteraction, autocomplete), "")
        assert pattern.name == "Full Lamp"
        assert isinstance(pattern.value, str)
        for user_id, channel_id in ((2, 5), (1, 6)):
            autocomplete = make_command_interaction(
                client, name="search", user_id=user_id, channel_id=channel_id, autocomplete=True
            )
            assert [choice.value for choice in await search_autocomplete(cast(BotInteraction, autocomplete), "")] == [
                "width:"
            ]

        # A slash command is owned by its cog, which can differ from the editor's owner.
        scope = client.ui.scope(object())
        cog = BuildCommands.__new__(BuildCommands)
        invoke = unwrap(cog.search_records.callback)
        no_matches = InteractionHarness(client=client, message_id=100)
        await invoke(cog, await scope.request(no_matches.source), query="zzzzz")
        assert payload_texts(no_matches.edits[0].kwargs["view"]) == [f"No matches. Try another query with {command}."]

        invocation = InteractionHarness(client=client, message_id=101)
        await invoke(cog, await scope.request(invocation.source), query=pattern.value)
        assert invocation.deferrals[0].kwargs["ephemeral"] is True
        key = sd.SessionKey.custom("contextual-search", (1, 5))
        (session,) = client.ui.sessions.get(key)
        root = session.root
        (match,) = (key for key in root.snapshot().handler_keys if key == "match" or key.endswith(".match"))

        selection = InteractionHarness(client=client, message_id=101)
        await root.dispatch(match, selection.source, ["0"], generation=root.generation)
        assert root.finished
        assert not ui.root.finished
        assert screen.workspace.answers["patterns"] == ["regular", "full_lamp"]
        assert build.patterns == ["Regular"]
        assert client.contextual_searches.active(invocation.source) is None
        await screen.workspace.history.undo()
        assert screen.workspace.answers["patterns"] == ["regular"]

        stale = InteractionHarness(client=client, message_id=101)
        request = await client.ui.scope(object()).request(stale.source)
        assert await unwrap(cog.search_records.callback)(cog, request, query=pattern.value) is None
        assert stale.sends[0].kwargs["ephemeral"] is True
        assert "This search ended" in str(stale.sends[0].kwargs["view"].to_components())


async def test_other_sizes_stage_a_range_and_formulas_alongside_the_measured_size() -> None:
    build = _door(door_width=3, door_height=3)
    workspace = editor(build).workspace
    child = ExpansionScreen(workspace)
    root = sd.MessageRoot(child, access=sd.Owner(7), timeout=None)
    assert_within_limits(commit_render(root))

    event = AsyncMock()
    await child._edit_axis("width", event)
    spec = event.present_form.call_args.args[0]
    save = event.present_form.call_args.kwargs["on_submit"]
    parsed = await spec.evaluate({"kind": "adjustable", "start": "3", "largest": "15", "step": "1"})
    assert not parsed.errors
    with transaction() as tx:
        await save(SimpleNamespace(values=parsed.values, transaction=tx))
    assert_within_limits(commit_render(root))

    await child._edit_timings(0, event)
    spec = event.present_form.call_args.args[0]
    save = event.present_form.call_args.kwargs["on_submit"]
    parsed = await spec.evaluate({"timings": "opening: 2w+3 gt"})
    assert not parsed.errors
    with transaction() as tx:
        await save(SimpleNamespace(values=parsed.values, transaction=tx))

    changes = workspace.changes()
    assert changes.keys() == {"details"}
    expansion = DoorParameterization.model_validate(cast(dict, changes["details"])["parameterization"])
    assert read_axis(expansion, "width") == AdjustableAxis(parameter="w", minimum=3, maximum_kind="finite", maximum=15)
    assert [(timing.method, timing.expression, timing.unit) for timing in expansion.branches[0].timings] == [
        ("opening", "2w+3", "game_tick")
    ]
    assert build.door_dimensions == (3, 3, None)
    assert build.parameterization is None
    assert any("Covers the size in your schematic" in text for text in payload_texts(commit_render(root)))

    assert (await workspace.history.undo()).applied
    undone = DoorParameterization.model_validate(workspace.answers["door_expansion"])
    assert undone.branches[0].timings == ()
    assert read_axis(undone, "width") == read_axis(expansion, "width")


async def test_an_invalid_value_stages_nothing_and_says_why() -> None:
    workspace = editor(_door()).workspace

    with transaction() as tx:
        await workspace.save_values(tx, {"display_name": "x" * 500})

    assert workspace.changes() == {}
    assert "Too long" in sl.text.source_text(workspace.notice)


async def test_preview_includes_staged_values_without_changing_the_stored_build() -> None:
    build = _door(description="1.20")
    screen = editor(build)
    assert screen.workspace.prefill({"description": "1.21"}) is None
    screen.open_child = AsyncMock()  # type: ignore[method-assign]

    await screen._preview(cast(sd.PressEvent, press_event()))

    preview = cast(AsyncMock, screen._render_build).call_args.args[0]
    assert preview.description == "1.21"
    assert preview is not build
    assert build.description == "1.20"


async def test_overall_size_can_be_undone_and_redone_across_two_modal_edits() -> None:
    screen = editor(_door())
    async with stage(screen) as ui:
        for size in ("3x4x5", "5x6x7"):
            form = await ui.press("build_size.edit", expect="form")
            await form.submit({"capture_size": size})

        await ui.press("local-undo")
        assert ui.has_text("Build dimensions: 3 x 4 x 5")
        await ui.press("local-undo")
        assert ui.is_visible("review")
        assert not ui.is_enabled("review")
        await ui.press("local-redo")
        assert ui.has_text("Build dimensions: 3 x 4 x 5")
        await ui.press("local-redo")
        assert ui.has_text("Build dimensions: 5 x 6 x 7")


async def test_review_lists_only_changed_fields_including_cleared_ones() -> None:
    screen = editor(_door(description="1.20", creators_ign=["Alice"], completion_time="2024"))
    await screen.projection.reload()
    assert screen.workspace.prefill({"description": None}) is None
    screen.confirming = True

    review = rendered(screen)

    assert "Description: *Not set*" in review
    assert "Alice" not in review
    assert "2024" not in review


_VALUED_TAGS = (
    ChoiceOption("compact", "Compact"),
    ChoiceOption("speed", "Speed", "numeric"),
    ChoiceOption("lit", "Lit", "boolean"),
)


def _payload(screen: sd.Screen[None]) -> str:
    """The display text of a screen's committed render, which must fit Discord's limits."""
    built = commit_render(sd.MessageRoot(screen, access=sd.Owner(7), timeout=None))
    assert_within_limits(built)
    return "\n".join(payload_texts(built))


def _showcase_editor(screen: BuildEditScreen, options: tuple[ChoiceOption, ...]) -> SectionEditorScreen:
    screen.workspace.option_sets = {**screen.workspace.option_sets, "approved_showcase_tags": options}
    (section,) = screen.workspace.sections
    return SectionEditorScreen(screen.workspace, section.id)


async def test_a_showcase_only_editor_sets_tag_values_checks_them_and_undoes_them() -> None:
    screen = editor(_door(), showcase_only=True)
    await screen.projection.reload()
    workspace = screen.workspace
    child = _showcase_editor(screen, _VALUED_TAGS)
    with transaction() as tx:
        event = Mock(spec=sl.ChoiceEvent, transaction=tx, selected=("compact", "speed"))
        await child._select_value("showcase_tags", event)
    assert "Speed: ⚠️ *Needs a value*" in _payload(child)
    assert "Speed: ⚠️ *Needs a value*" in rendered(screen)

    press = Mock(spec=sl.ChoiceEvent, selected=("speed",), present_form=AsyncMock())
    await child.showcase_tags["showcase_tags"]._open_value_form(press)
    form = press.present_form.call_args
    spec: sl.forms.FormSpec[Any] = form.args[0]

    rejected = await spec.evaluate({"value": "fast"})
    assert "expects a number" in sl.text.source_text(rejected.errors[0].message)
    accepted = await spec.evaluate({"value": " 1.50 "})
    with transaction() as tx:
        await form.kwargs["on_submit"](Mock(spec=sl.SubmitEvent, transaction=tx, values=accepted.values))

    assert workspace.changes() == {"showcase_tags": [{"key": "compact"}, {"key": "speed", "value": "1.50"}]}
    assert "Speed: 1.50" in _payload(SectionEditorScreen(workspace, child.section_id))
    await workspace.history.undo()
    assert workspace.answers["showcase_tags"] == [{"key": "compact"}, {"key": "speed"}]
