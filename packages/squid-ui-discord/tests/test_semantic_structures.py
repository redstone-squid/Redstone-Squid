"""Semantic structures select legal Discord representations."""

import discord
import pytest

import squid_ui as sl
from squid_ui import scene
from squid_ui.authoring.semantic import (
    Choice,
    Choices,
    Column,
    Details,
    Field,
    Fields,
    Item,
    Items,
    Media,
    MediaItem,
    Navigation,
    NavOption,
    Note,
    Paragraph,
    Section,
    Table,
    TableRow,
)
from squid_ui.content.text import Markup
from squid_ui.ext.discord import DISCORD_V1_DPY27, DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.rendering import render_static
from squid_ui.interactions.ownership import Controlled
from squid_ui.pages import PagePosition
from squid_ui.planning import plan
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.target import Target
from squid_ui.runtime import PresentationState


async def _ignore(_event: object) -> None: ...


def test_single_choices_use_a_picker_at_both_sizes() -> None:
    small = Choices(
        "size", tuple(Choice(str(index), str(index)) for index in range(3)), selection=Controlled((), _ignore)
    )
    large = Choices(
        "size", tuple(Choice(str(index), str(index)) for index in range(6)), selection=Controlled((), _ignore)
    )

    assert isinstance(
        plan(small, target=DISCORD_V2_DPY27).scene.expect_body(discord_scene.ComponentsV2).children[0],
        discord_scene.Select,
    )
    assert isinstance(
        plan(large, target=DISCORD_V2_DPY27).scene.expect_body(discord_scene.ComponentsV2).children[0],
        discord_scene.Select,
    )


def test_items_switch_from_overview_to_focused_content_through_session_state() -> None:
    session = PresentationState()
    document = Items(
        "catalog",
        (
            Item("one", sl.semantic.ItemLabel("One"), (Paragraph("first detail"),), "first"),
            Item("two", sl.semantic.ItemLabel("Two"), (Paragraph("second detail"),), "second"),
        ),
    )
    overview = plan(document, target=DISCORD_V2_DPY27, session=session)
    session.set_node_value("catalog", "two")
    focused = plan(document, target=DISCORD_V2_DPY27, session=session)

    assert any(
        isinstance(node, discord_scene.Select)
        for node in overview.scene.expect_body(discord_scene.ComponentsV2).children
    )
    assert any(
        isinstance(node, discord_scene.Text) and "second detail" in node.content
        for node in focused.scene.expect_body(discord_scene.ComponentsV2).children
    )


def test_details_disclosure_is_presentation_state() -> None:
    session = PresentationState()
    document = Details("debug", sl.semantic.Summary("Debug details"), (Paragraph("hidden body"),))

    closed = plan(document, target=DISCORD_V2_DPY27, session=session)
    session.set_node_value("debug", value=True)
    opened = plan(document, target=DISCORD_V2_DPY27, session=session)

    assert not any(
        isinstance(node, discord_scene.Text) and "hidden body" in node.content
        for node in closed.scene.expect_body(discord_scene.ComponentsV2).children
    )
    assert any(
        isinstance(node, discord_scene.Text) and "hidden body" in node.content
        for node in opened.scene.expect_body(discord_scene.ComponentsV2).children
    )


def test_an_unset_selection_is_distinguishable_from_an_empty_one() -> None:
    session = PresentationState()

    assert session.node_values.get("catalog", "two") == "two"
    session.set_node_value("catalog", None)
    assert session.node_values.get("catalog", "two") is None


def test_navigation_groups_six_destinations() -> None:
    document = Navigation("tabs", tuple(NavOption(str(index), f"Tab {index}") for index in range(6)))

    assert isinstance(
        plan(document, target=DISCORD_V2_DPY27).scene.expect_body(discord_scene.ComponentsV2).children[0],
        discord_scene.Select,
    )


def test_large_semantic_pickers_keep_keyed_pages_within_native_limits() -> None:
    choices = Choices(
        "size", tuple(Choice(str(index), f"Choice {index}") for index in range(36)), selection=Controlled((), _ignore)
    )
    items = Items(
        "catalog",
        tuple(
            Item(str(index), sl.semantic.ItemLabel(f"Item {index}"), (Paragraph(f"Detail {index}"),))
            for index in range(36)
        ),
    )
    navigation = Navigation("tabs", tuple(NavOption(str(index), f"Tab {index}") for index in range(36)))

    choice_plan = plan(choices, target=DISCORD_V2_DPY27, positions={"size.choices": PagePosition(page=1)})
    item_plan = plan(items, target=DISCORD_V2_DPY27, positions={"catalog.items": PagePosition(page=1)})
    navigation_plan = plan(navigation, target=DISCORD_V2_DPY27, positions={"tabs.destinations": PagePosition(page=1)})

    choice_select = next(
        node
        for node in choice_plan.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
    )
    item_select = next(
        node
        for node in item_plan.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
    )
    navigation_select = next(
        node
        for node in navigation_plan.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
    )
    assert 1 <= len(choice_select.options) <= 25
    assert 1 <= len(item_select.options) <= 25
    first_items = plan(items, target=DISCORD_V2_DPY27)
    first_item_select = next(
        node
        for node in first_items.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
    )
    assert [option.value for option in (*first_item_select.options, *item_select.options)] == [
        str(i) for i in range(36)
    ]
    assert 1 <= len(navigation_select.options) <= 25
    first_navigation = plan(navigation, target=DISCORD_V2_DPY27)
    first_select = next(
        node
        for node in first_navigation.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
    )
    assert [option.value for option in (*first_select.options, *navigation_select.options)] == [
        str(i) for i in range(36)
    ]
    assert [(pager.key, pager.page, pager.pages) for pager in choice_plan.scene.pagers] == [("size.choices", 1, 2)]
    assert [(pager.key, pager.page, pager.pages) for pager in item_plan.scene.pagers] == [("catalog.items", 1, 2)]
    assert [(pager.key, pager.page, pager.pages) for pager in navigation_plan.scene.pagers] == [
        ("tabs.destinations", 1, 2)
    ]


def test_keyed_item_page_stays_with_its_anchor_when_entries_are_inserted() -> None:
    session = PresentationState()
    original = tuple(
        Item(str(index), sl.semantic.ItemLabel(f"Item {index}"), (Paragraph("detail"),)) for index in range(36)
    )
    first = plan(Items("catalog", original), target=DISCORD_V2_DPY27, session=session)
    session.apply_updates(first.session_updates)
    session.move_cursor("catalog.items", PagePosition(page=1))
    second_page = plan(Items("catalog", original), target=DISCORD_V2_DPY27, session=session)
    session.apply_updates(second_page.session_updates)
    anchor = (
        next(
            node
            for node in second_page.scene.expect_body(discord_scene.ComponentsV2).children
            if isinstance(node, discord_scene.Select)
        )
        .options[0]
        .value
    )
    assert session.cursor("catalog.items").position.anchor == anchor

    inserted = (Item("new", sl.semantic.ItemLabel("New"), (Paragraph("detail"),)), *original)
    replanned = plan(Items("catalog", inserted), target=DISCORD_V2_DPY27, session=session)
    values = {
        option.value
        for node in replanned.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
        for option in node.options
    }
    assert anchor in values


def test_choices_minimum_zero_allows_deselecting_all() -> None:
    document = Choices(
        "size", tuple(Choice(str(index), str(index)) for index in range(6)), Controlled((), _ignore), minimum=0
    )

    select = next(
        node
        for node in plan(document, target=DISCORD_V2_DPY27).scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
    )
    assert select.min_values == 0


def test_cross_page_multi_choice_requires_an_explicit_grouping_model() -> None:
    document = Choices(
        "many", tuple(Choice(str(index), str(index)) for index in range(36)), Controlled((), _ignore), maximum=2
    )

    with pytest.raises(CompositionInfeasibleError):
        plan(document, target=DISCORD_V2_DPY27)


def test_tables_and_media_choose_mechanical_target_shapes() -> None:
    table = Table(
        sl.semantic.Columns((Column("name", "Name"), Column("value", "Value"))),
        (TableRow("one", ("Alpha", "1")), TableRow("two", ("Beta", "2"))),
        "stats",
    )
    media = Media(tuple(MediaItem(str(index), f"https://example.invalid/{index}.png") for index in range(12)), "shots")

    table_scene = plan(table, target=DISCORD_V2_DPY27).scene
    media_scene = plan(media, target=DISCORD_V2_DPY27).scene

    table_text = table_scene.expect_body(discord_scene.ComponentsV2).children[0]
    assert isinstance(table_text, discord_scene.Text)
    assert table_text.content == "Name: Alpha\nValue: 1"
    galleries = [
        node
        for node in media_scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Gallery)
    ]
    assert sum(len(gallery.items) for gallery in galleries) == 12


def test_a_section_carries_house_colour_a_lead_image_and_small_print() -> None:
    document = Section(
        sl.semantic.Heading("Title"),
        (Paragraph("body"), Note("Submission ID: 5")),
        accent=0x43B581,
        thumbnail="https://example.invalid/lead.png",
    )

    planned = plan(document, target=DISCORD_V2_DPY27).scene
    panel = planned.expect_body(discord_scene.ComponentsV2).children[0]

    assert isinstance(panel, discord_scene.Panel)
    assert panel.accent == 0x43B581
    lead = panel.children[0]
    assert isinstance(lead, discord_scene.Section)
    assert lead.texts[0].content == "## Title"
    assert lead.accessory == discord_scene.Thumbnail("https://example.invalid/lead.png")
    assert panel.children[1] == discord_scene.Text("body", markup=Markup.DISCORD_MARKDOWN)
    assert panel.children[-1] == discord_scene.Text("-# Submission ID: 5", markup=Markup.DISCORD_MARKDOWN)


def test_nested_sections_flatten_inside_the_outer_discord_container() -> None:
    document = Section(
        sl.semantic.Heading("Help"),
        (
            Paragraph("Choose a workflow."),
            Section(
                sl.semantic.Heading("Build"),
                (Fields((Field("build", "/build", "Submit a build."),)),),
            ),
            Section(
                sl.semantic.Heading("Discover"),
                (Fields((Field("search", "/search", "Find a build."),)),),
            ),
        ),
    )

    presentation = render_static(document)
    panel = presentation.layout.to_components()[0]

    assert panel["type"] == discord.ComponentType.container.value
    assert all(
        child["type"]
        in {
            discord.ComponentType.action_row.value,
            discord.ComponentType.section.value,
            discord.ComponentType.text_display.value,
            discord.ComponentType.media_gallery.value,
            discord.ComponentType.file.value,
            discord.ComponentType.separator.value,
        }
        for child in panel["components"]
    )
    assert "Build" in str(panel) and "Discover" in str(panel)


def test_palette_resolves_inherited_exact_and_explicitly_absent_accents() -> None:
    document = (
        sl.section("inherited"),
        sl.section("absent", accent=None),
        sl.section("exact", accent=0x123456),
        sl.section(title=sl.heading("brand"), accent=sl.AccentRole.BRAND),
        sl.article(sl.heading("warning"), accent=sl.Tone.WARNING),
        sl.aside("semantic", tone=sl.Tone.WARNING),
    )

    panels = (
        plan(
            document,
            target=DISCORD_V2_DPY27,
            palette=sl.Palette(brand=0xABCDEF, warning=0x654321),
        )
        .scene.expect_body(discord_scene.ComponentsV2)
        .children
    )

    assert [panel.accent for panel in panels if isinstance(panel, discord_scene.Panel)] == [
        0xABCDEF,
        None,
        0x123456,
        0xABCDEF,
        0x654321,
        0x654321,
    ]


def test_palette_scope_is_dynamic_and_does_not_leak_to_siblings() -> None:
    document = (
        sl.section("outer before", accent=sl.Tone.INFO),
        sl.themed(sl.Palette(info=0x222222), sl.section("inner", accent=sl.Tone.INFO)),
        sl.section("outer after", accent=sl.Tone.INFO),
    )

    panels = (
        plan(document, target=DISCORD_V2_DPY27, palette=sl.Palette(info=0x111111))
        .scene.expect_body(discord_scene.ComponentsV2)
        .children
    )

    assert [panel.accent for panel in panels if isinstance(panel, discord_scene.Panel)] == [
        0x111111,
        0x222222,
        0x111111,
    ]


def test_fields_step_down_their_own_ladders_and_never_lose_a_field() -> None:
    document = Section(
        sl.semantic.Heading("Fields"),
        (Fields(tuple(Field(str(index), f"Field {index}", "v" * 400, fallbacks=("short",)) for index in range(20))),),
    )

    panel = plan(document, target=DISCORD_V2_DPY27).scene.expect_body(discord_scene.ComponentsV2).children[0]

    assert isinstance(panel, discord_scene.Panel)
    body = "\n".join(child.content for child in panel.children if isinstance(child, discord_scene.Text))
    assert all(f"Field {index}:" in body for index in range(20))
    assert "short" in body


@pytest.mark.parametrize("media_type", ["image/png", "video/mp4"])
def test_media_collects_assets_and_renders_attachment_previews(media_type: str) -> None:
    asset = sl.assets.Asset("preview", "preview.bin", media_type, sl.assets.InlineAsset(b"preview"))
    document = sl.stack(
        sl.media(sl.media_item(asset, description="Preview"), "https://example.invalid/image.png", key="media"),
        sl.download(asset, label="Save", key="save"),
    )
    result = plan(document, target=DISCORD_V2_DPY27)
    assert len(result.scene.assets) == 1
    assert result.asset("preview") == asset
    assert scene.Codec.loads(scene.Codec.dumps(result.scene)) == result.scene
    gallery = next(
        node
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Gallery)
    )
    assert gallery.items[0].asset_name == "preview.bin"
    assert any(
        item.url == "https://example.invalid/image.png"
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Gallery)
        for item in node.items
    )
    presentation = render_static(document)
    components = presentation.layout.to_components()
    assert components[0]["items"][0]["media"]["url"] == "attachment://preview.bin"
    assert components[0]["items"][0]["description"] == "Preview"


def test_figure_collects_asset_for_classic_embed() -> None:
    asset = sl.assets.Asset("preview", "preview.png", "image/png", sl.assets.InlineAsset(b"preview"))
    result = plan(sl.figure(asset, caption="Preview"), target=DISCORD_V1_DPY27)
    assert len(result.scene.assets) == 1
    assert result.scene.body.embeds[0].image is not None
    assert result.scene.body.embeds[0].image.asset_name == "preview.png"
    assert scene.Codec.loads(scene.Codec.dumps(result.scene)) == result.scene


@pytest.mark.parametrize("target", [DISCORD_V1_DPY27, DISCORD_V2_DPY27])
@pytest.mark.parametrize("base", list(sl.Tone))
def test_custom_roles_preserve_builtin_target_behavior(target: Target, base: sl.Tone) -> None:
    async def pressed(_event: sl.ActionEvent) -> None:
        pass

    def document(tone: sl.Tone | sl.Role) -> sl.LayoutNode:
        return sl.stack(
            sl.section("accent", accent=tone),
            sl.status("status", tone=tone),
            sl.actions(
                *(sl.action(f"Action {i}", pressed, key=str(i), tone=tone) for i in range(6)),
                key="actions",
                overflow=sl.semantic.ControlOverflow.MENU_FIRST,
            ),
        )

    builtin = plan(document(base), target=target)
    custom = plan(document(sl.Role("app.custom", base)), target=target)

    assert custom.scene == builtin.scene


def test_custom_role_marker_and_scoped_colour_are_resolved_before_scene_encoding() -> None:
    pending = sl.Role("build.pending", sl.Tone.WARNING, marker="⏳ ")
    document = sl.themed(
        sl.Palette(roles={pending.name: 0x123456}),
        sl.section(sl.status("Pending", tone=pending), accent=pending),
    )
    result = plan(document, target=DISCORD_V2_DPY27)
    panel = result.scene.expect_body(discord_scene.ComponentsV2).children[0]
    assert isinstance(panel, discord_scene.Panel)
    assert panel.accent == 0x123456
    assert panel.children == (discord_scene.Text("⏳ Pending", markup=Markup.DISCORD_MARKDOWN),)
    assert scene.Codec.loads(scene.Codec.dumps(result.scene)) == result.scene
