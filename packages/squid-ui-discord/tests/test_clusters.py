import squid_ui as sl
from squid_ui.ext.discord import DISCORD_V2_DPY27, scene
from squid_ui.planning import plan


async def edit(_event: sl.PressEvent) -> None:
    pass


def test_cluster_places_one_button_beside_its_text() -> None:
    text = sl.paragraph("Description")
    row = sl.action_row(sl.action("Edit", edit, key="edit"))
    result = plan((sl.cluster(text, row).unbreakable(), sl.stack(text, row, key="stack")), target=DISCORD_V2_DPY27)

    section, stacked_text, stacked_row = result.scene.expect_body(scene.ComponentsV2).children
    assert isinstance(section, scene.Section)
    assert isinstance(section.accessory, scene.Button)
    assert section.accessory.action in result.bindings
    assert section.texts == (stacked_text,)
    assert isinstance(stacked_row, scene.Row)


def test_cluster_places_an_avatar_beside_the_message() -> None:
    avatar = "https://example.com/avatar.png"
    result = plan(sl.cluster(sl.paragraph("Original message"), sl.figure(avatar)), target=DISCORD_V2_DPY27)

    (section,) = result.scene.expect_body(scene.ComponentsV2).children
    assert isinstance(section, scene.Section)
    assert section.accessory == scene.Thumbnail(avatar)
