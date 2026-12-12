"""Editing a saved build through the build form's sections, staged until the user applies them."""

from dataclasses import replace
from decimal import Decimal
from inspect import unwrap
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import ANY, AsyncMock, Mock, patch

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.search.contextual import ContextualSearches, search_autocomplete
from squid.bot.submission.cog import BuildCommands
from squid.bot.submission.ui.build_edit import BuildEditScreen
from squid.bot.submission.ui.credits import CreditEditor
from squid.bot.submission.ui.editor import EditorSection
from squid.bot.submission.ui.expandable_size import ExpansionScreen
from squid.bot.submission.ui.sections import SectionEditorScreen, modal_chunks, present_chunk_form
from squid.bot.utils.autocomplete import BotInteraction
from squid.core.actors import AnonymousActor
from squid.core.builds.application import BuildService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import name_credits, read_credits
from squid.core.builds.domain.expandable_size import AdjustableAxis, read_axis
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.form import ChoiceOption, FormManifest, VisibilityOperator, VisibilityRule
from squid.core.builds.models import Build, Door, Extender, OtherBuild
from squid.core.suggestions.application import SuggestionRegistry, SuggestionService, SuggestionSource
from squid.core.suggestions.infrastructure.providers import StaticProvider
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition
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


@pytest.mark.parametrize("build_type", [Door, Extender, OtherBuild])
async def test_every_category_renders_its_form_sections_within_discord_limits(build_type: Any) -> None:
    screen = editor(build_type(id=1, submission_status=BuildStatus.APPROVED, submitter_account_id=1))
    await screen.projection.reload()

    assert screen.workspace.sections
    root = sd.MessageRoot(screen, access=sd.Owner(7), timeout=None)
    assert_within_limits(commit_render(root))


async def test_missing_initial_build_offers_a_new_editor_instead_of_waiting() -> None:
    screen = editor(_door())
    screen._seed = None
    cast(AsyncMock, screen.controller._client.current_application().builds.get).return_value = None
    async with stage(screen) as ui:
        assert "Could not load this build." in " ".join(ui.texts())
        assert ui.query('Button[label="Open new editor"][disabled=false]').exists()


async def test_section_buttons_follow_their_section_across_a_reorder() -> None:
    screen = editor(_door())
    await screen.projection.reload()
    sections = [EditorSection("first", "First section"), EditorSection("second", "Second section")]
    with patch.object(screen, "_sections", return_value=sections), patch.object(screen, "_edit_section") as edit:
        async with stage(screen, owner=object()) as ui:
            for expected in (("first", "second"), ("second", "first")):
                visible = [text for text in ui.texts() if text in {"First section", "Second section"}]
                assert visible == [f"{key.title()} section" for key in expected]
                for key in expected:
                    await ui.press(f"{key}.edit")
                    edit.assert_awaited_with(key, ANY)
                if expected[0] == "first":
                    sections.reverse()
                    ui.root.runtime.invalidate(screen)
                    await ui.root.refresh()


async def test_editor_renders_both_histories_when_saved_refresh_fails() -> None:
    screen = editor(_door(description="1.20"))
    cast(AsyncMock, screen.controller._client.current_application().builds.get).side_effect = RuntimeError(
        "reload failed"
    )
    with transaction() as tx:
        await screen.workspace.save_values(tx, {"description": "1.21"})
    async with stage(screen) as ui:
        await ui.press("review")
        await ui.press("apply")

        assert screen.controller.refresh_failed
        assert screen.controller.undoable
        assert screen.workspace.history.can_undo
        ui.control("refresh-saved")
        assert ui.control("local-undo").payload["label"] == "Undo"
        assert ui.control("edit-undo").payload["label"] == "Undo “Save build changes”"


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


@pytest.mark.usefixtures("discord_screen_context")
async def test_profile_nomination_preserves_the_separately_entered_credit_name() -> None:
    profile_id = "12345678-1234-4321-8765-123456789abc"
    profile = SuggestionSource("creator_profiles", StaticProvider.labelled(((profile_id, "Alice"),)))
    workspace = editor(Door(id=1, submission_status=BuildStatus.PENDING, submitter_account_id=1)).workspace
    async with stage(CreditEditor(workspace, "credits")) as ui:
        serve(
            ui.interaction.client,
            SimpleNamespace(suggestions=SuggestionService(SuggestionRegistry.of((profile,)), actor=AnonymousActor())),
        )
        form = await ui.press("add-name", expect="form")
        await form.submit({"kind": "name", "name": "RedFox", "profile_query": "Alice", "role": "creator"})
        await ui.select("credit-match", ["0"])
    credits = read_credits(workspace.answers["credits"])
    assert credits[0].name == "RedFox"
    assert str(credits[0].proposed_account_id) == profile_id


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


def test_editor_derivations_share_normalization_without_sharing_answer_dicts() -> None:
    workspace = edit_workspace(_door(description="1.20"))
    with patch.object(
        FormManifest, "apply_defaults", autospec=True, side_effect=FormManifest.apply_defaults
    ) as normalize:
        answers = workspace.answers
        fields = workspace.fields
        sections = workspace.sections
        answers["description"] = "changed by caller"

        assert workspace.answers["description"] == "1.20"
        assert workspace.fields is fields
        assert workspace.sections is sections
        assert normalize.call_count == 1

        assert workspace.prefill({"description": "1.21"}) is None
        assert workspace.answers["description"] == "1.21"
        assert workspace.fields == fields
        assert workspace.sections == sections

        workspace.reset(_door(description="1.22"))
        assert workspace.answers["description"] == "1.22"


def test_editor_visibility_follows_staged_answers_and_rollback() -> None:
    workspace = edit_workspace(_door(description="1.20"))
    workspace.manifest = replace(
        workspace.manifest,
        common_sections=tuple(
            replace(
                section,
                fields=tuple(
                    replace(field, visible_when=VisibilityRule("description", VisibilityOperator.EQUALS, "1.21"))
                    if field.id == "display_name"
                    else field
                    for field in section.fields
                ),
            )
            for section in workspace.manifest.common_sections
        ),
    )
    assert "display_name" not in {field.id for field in workspace.fields}
    before = workspace.sections

    def stage_and_abort() -> None:
        with transaction():
            assert workspace.prefill({"description": "1.21"}) is None
            assert "display_name" in {field.id for field in workspace.fields}
            assert "display_name" in {field.id for section in workspace.sections for field in section.fields}
            raise ValueError("abort")

    with pytest.raises(ValueError, match="abort"):
        stage_and_abort()
    assert workspace.answers["description"] == "1.20"
    assert workspace.sections is before
    assert "display_name" not in {field.id for field in workspace.fields}

    with transaction():
        assert workspace.prefill({"description": "1.21"}) is None
    assert "display_name" in {field.id for field in workspace.fields}
    assert "display_name" in {field.id for section in workspace.sections for field in section.fields}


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


async def test_other_sizes_reject_a_range_that_cannot_reach_its_maximum() -> None:
    workspace = editor(_door(door_width=3, door_height=3)).workspace
    event = AsyncMock()
    await ExpansionScreen(workspace)._edit_axis("width", event)
    spec = event.present_form.call_args.args[0]

    parsed = await spec.evaluate({"kind": "adjustable", "start": "3", "largest": "8", "step": "2"})

    assert parsed.errors


async def test_section_modal_allows_an_unchanged_invalid_timing() -> None:
    workspace = editor(_door(normal_opening_time=-20, normal_closing_time=20)).workspace
    section = workspace.section("door_timing")
    assert section is not None
    event = AsyncMock()
    await present_chunk_form(workspace, modal_chunks(section)[0], event)
    form = event.present_form.call_args.args[0]
    save = event.present_form.call_args.kwargs["on_submit"]

    parsed = await form.evaluate({"opening_time": "-1s", "visible_opening_time": "2s"})
    assert not parsed.errors
    with transaction() as tx:
        await save(SimpleNamespace(values=parsed.values, attempted=parsed.attempted, transaction=tx))
    details = cast(dict, workspace.changes()["details"])
    assert (details["normal_opening_time"], details["visible_opening_time"]) == (-20, 40)

    await present_chunk_form(workspace, modal_chunks(section)[0], event)
    form = event.present_form.call_args.args[0]
    save = event.present_form.call_args.kwargs["on_submit"]
    parsed = await form.evaluate({"opening_time": "-2s", "visible_opening_time": "2s"})
    assert not parsed.errors
    with transaction() as tx:
        await save(SimpleNamespace(values=parsed.values, attempted=parsed.attempted, transaction=tx))
    details = cast(dict, workspace.changes()["details"])
    assert (details["normal_opening_time"], details["visible_opening_time"]) == (-20, 40)
    assert "Too small" in sl.text.source_text(workspace.notice)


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
        assert any("Build dimensions: 3 x 4 x 5" in text for text in ui.texts())
        await ui.press("local-undo")
        assert ui.control("review").payload["disabled"]
        await ui.press("local-redo")
        assert any("Build dimensions: 3 x 4 x 5" in text for text in ui.texts())
        await ui.press("local-redo")
        assert any("Build dimensions: 5 x 6 x 7" in text for text in ui.texts())


@pytest.mark.parametrize("description", [None, "First build"])
async def test_review_actions_follow_undo_and_redo_while_reviewing(description: str | None) -> None:
    screen = editor(_door())
    ws = screen.workspace
    ws.is_moderator = False
    async with stage(screen) as ui:
        assert ui.control("review").payload["disabled"]
        assert ws.prefill({"description": description}) is None
        with transaction() as tx:
            await ws.save_values(tx, {"opening_width": 2})
        await ui.root.refresh()
        await ui.press("review")
        assert ui.control("apply").payload["label"] == "Submit for review"

        await ui.press("local-undo")
        assert ui.control("apply").payload["label"] == "Apply changes"
        assert ui.control("apply").payload["disabled"] is (description is None)
        if description is None:
            assert any("No changes to review" in text for text in ui.texts())
        await ui.press("local-redo")
        assert not ui.control("apply").payload["disabled"]
        assert ui.control("apply").payload["label"] == "Submit for review"


async def test_review_lists_only_changed_fields_including_cleared_ones() -> None:
    screen = editor(_door(description="1.20", creators_ign=["Alice"], completion_time="2024"))
    await screen.projection.reload()
    assert screen.workspace.prefill({"description": None}) is None
    screen.confirming = True

    review = rendered(screen)

    assert "Description: *Not set*" in review
    assert "Alice" not in review
    assert "2024" not in review


async def test_names_outside_the_catalogue_are_edited_as_other_restrictions() -> None:
    build = _door(component_restrictions=["Observerless"], miscellaneous_restrictions=["Hand-wired"])
    screen = editor(build)
    await screen.projection.reload()
    workspace = screen.workspace

    assert workspace.answers["restriction_proposals"] == ["Hand-wired"]
    assert "Hand-wired" in rendered(screen)
    # Kept names are written back, so an unrelated save never drops them.
    with transaction() as tx:
        await workspace.save_values(tx, {"display_name": "Door"})
    assert "miscellaneous_restrictions" not in workspace.changes()

    with transaction() as tx:
        await workspace.save_values(tx, {"restriction_proposals": []})

    assert workspace.changes()["miscellaneous_restrictions"] == ["Observerless"]
    screen.confirming = True
    assert "Other restrictions" in rendered(screen)


async def test_a_showcase_only_editor_offers_just_the_tags() -> None:
    build = _door(description="1.20", miscellaneous_restrictions=["Hand-wired"])
    screen = editor(build, showcase_only=True)
    await screen.projection.reload()
    workspace = screen.workspace

    assert [field.id for section in workspace.sections for field in section.fields] == ["showcase_tags"]
    text = rendered(screen)
    assert "Edit tags" in text
    assert "Hand-wired" not in text
    with transaction() as tx:
        await workspace.save_values(tx, {"showcase_tags": [{"key": "compact"}]})
    assert workspace.changes() == {"showcase_tags": [{"key": "compact"}]}


async def test_picking_showcase_tags_keeps_the_values_of_tags_that_stay() -> None:
    speed = TagDefinition(
        stable_key="speed",
        display_name="Speed",
        authority=TagAuthority.USER,
        semantic_kind=TagSemanticKind.SHOWCASE,
        value_type=TagValueType.NUMERIC,
        moderation_status=TagModerationStatus.APPROVED,
    )
    screen = editor(_door(tags=[TagAssignment(speed, Decimal("1.5"))]))
    await screen.projection.reload()
    section = next(
        section for section in screen.workspace.sections if "showcase_tags" in {f.id for f in section.fields}
    )
    child = SectionEditorScreen(screen.workspace, section.id)
    assert "speed: 1.5" in _payload(child)

    with transaction() as tx:
        event = Mock(spec=sl.ChoiceEvent, transaction=tx, selected=("speed", "compact"))
        await child._select_value("showcase_tags", event)

    assert screen.workspace.answers["showcase_tags"] == [{"key": "speed", "value": "1.5"}, {"key": "compact"}]
    assert screen.workspace.changes() == {"showcase_tags": [{"key": "speed", "value": "1.5"}, {"key": "compact"}]}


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


async def test_edition_change_keeps_conflicting_tags_available_for_removal() -> None:
    screen = editor(_door(version_spec="Java"), showcase_only=True)
    await screen.projection.reload()
    workspace = screen.workspace
    java = ChoiceOption("java", "Java mechanic", edition="Java")
    bedrock = ChoiceOption("bedrock", "Bedrock mechanic", edition="Bedrock")
    child = _showcase_editor(screen, (java, bedrock))
    field = next(field for field in workspace.fields if field.id == "showcase_tags")
    assert child._matching_options(field) == (java,)
    with transaction() as tx:
        await workspace.save_values(tx, {"showcase_tags": [{"key": "java"}]})
    with transaction() as tx:
        await workspace.save_values(tx, {"compatibility": {"editions": [{"edition": "Bedrock", "claims": []}]}})
    assert child._matching_options(field, ["java"]) == (java, bedrock)
    with transaction() as tx:
        await child._select_value("showcase_tags", Mock(transaction=tx, selected=()))
    assert workspace.answers["showcase_tags"] == []
    assert child._matching_options(field) == (bedrock,)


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


async def test_a_boolean_tag_value_is_chosen_as_yes_or_no() -> None:
    screen = editor(_door(), showcase_only=True)
    child = _showcase_editor(screen, _VALUED_TAGS)
    assert screen.workspace.prefill({"showcase_tags": [{"key": "lit"}]}) is None
    press = Mock(spec=sl.ChoiceEvent, selected=("lit",), present_form=AsyncMock())

    await child.showcase_tags["showcase_tags"]._open_value_form(press)

    spec: sl.forms.FormSpec[Any] = press.present_form.call_args.args[0]
    assert (await spec.evaluate({"value": "false"})).values == {"value": "false"}


async def test_many_valued_showcase_tags_render_within_discord_limits() -> None:
    options = tuple(ChoiceOption(f"tag_{index}", f"Tag {index}", "text") for index in range(26))
    screen = editor(_door(), showcase_only=True)
    child = _showcase_editor(screen, options)
    tags = [{"key": option.value, "value": "x" * 32} for option in options]
    tags[0]["value"] = "x" * 101
    del tags[-1]["value"]
    assert screen.workspace.prefill({"showcase_tags": tags}) is None

    limits = replace(sd.limits.LIMITS, total_text=768)
    target = replace(sd.DISCORD_V2_DPY27, limits=limits)
    view = commit_render(sd.MessageRoot(child, target=target, access=sd.Owner(7), timeout=None))
    assert_within_limits(view, limits=limits)
    assert any("Tag 0: " in text for text in payload_texts(view))
    (menu,) = (
        item
        for item in view.walk_children()
        if isinstance(item, discord.ui.Select) and item.placeholder == "Set a tag's value…"
    )
    assert [option.label for option in menu.options] == ["Tag 25", *(f"Tag {index}" for index in range(24))]
    assert menu.options[1].description == "x" * 100

    async with stage(_showcase_editor(screen, options)) as ui:
        await ui.press(
            next(
                key
                for key in ui.root.snapshot().handler_keys
                if "__cursor_next." in key and "values_showcase_tags" in key
            )
        )
        assert ui.control("values_showcase_tags").payload["options"][0]["value"] == "tag_24"
