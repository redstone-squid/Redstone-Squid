"""Native galleries keep exact grouping and share declared attachment resources."""

from dataclasses import replace

import pytest

import squid_ui as sl
from squid_ui.authoring.semantic import Document
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.target import AdapterProfile
from squid_ui.target_types import Axis

ADAPTER = AdapterProfile(DiscordAdapter, "native-media", "1")
TARGET = components_v2_target(ADAPTER)


@pytest.mark.parametrize("explicit_url", [False, True])
def test_native_gallery_and_file_share_one_attachment_without_losing_metadata(explicit_url: bool) -> None:
    asset = sl.file(b"image", filename="preview.png", media_type="image/png")
    item = native.GalleryItem(
        f"attachment://{asset.name}" if explicit_url else "", sl.strong("Preview"), spoiler=True, asset_name=asset.name
    )
    node = sl.paginated(
        native.Gallery((item,)), native.File(asset.key, asset.name, asset.media_type, spoiler=True), key="r", title="R"
    )
    result = plan(Document((node,), assets=(asset,)), target=TARGET, strict=True)
    assert result.certificate is CertificateScope.FAMILY
    assert result.cost.get(Axis.ATTACHMENTS) == 1
    assert result.cost.get(Axis.COMPONENTS) == 2
    assert result.scene.body.children == (
        discord_scene.Gallery(
            (discord_scene.GalleryItem(f"attachment://{asset.name}", "Preview", spoiler=True, asset_name=asset.name),)
        ),
        discord_scene.File(asset_key=asset.key, name=asset.name, media_type=asset.media_type, spoiler=True),
    )
    assert not result.report.events


@pytest.mark.parametrize("count", [0, 3])
def test_exact_gallery_cannot_be_split_or_empty_to_evade_native_limits(count: int) -> None:
    node = native.Gallery(tuple(f"https://example.com/{i}.png" for i in range(count)))
    with pytest.raises(CompositionInfeasibleError):
        plan(
            sl.paginated(node, key="r", title="R"),
            target=components_v2_target(ADAPTER, limits=V2Limits(gallery_items=2)),
        )


@pytest.mark.parametrize("mismatch", ["missing", "name", "media_type", "gallery_url", "gallery_name"])
def test_native_media_rejects_missing_or_mismatched_assets(mismatch: str) -> None:
    asset = sl.file(b"image", filename="preview.png", media_type="image/png")
    file = native.File(asset.key, asset.name, asset.media_type)
    node: native.Node = file
    if mismatch == "name":
        node = replace(file, name="wrong.png")
    elif mismatch == "media_type":
        node = replace(file, media_type="text/plain")
    elif mismatch.startswith("gallery"):
        item = native.GalleryItem(
            "https://example.com/wrong.png" if mismatch == "gallery_url" else f"attachment://{asset.name}",
            asset_name=asset.name if mismatch == "gallery_url" else "wrong.png",
        )
        node = native.Gallery((item,))
    document = Document((sl.paginated(node, key="r", title="R"),), assets=() if mismatch == "missing" else (asset,))
    with pytest.raises(CompositionInfeasibleError):
        plan(document, target=TARGET)
