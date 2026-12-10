"""Turning a plan's declarative assets into Discord files.

Shared by every path that can carry an attachment — a mount's delivery, a sessionless
composition, and a fragment contributed to someone else's view — so a file behaves the same
way wherever it was planned.
"""

import io
from collections.abc import Sequence

import discord
from squid_ui.content.assets import Asset
from squid_ui.errors import LayoutInvariantError, LimitViolationError
from squid_ui.ext.discord.limits import LIMITS
from squid_ui.planning.result import PlanResult


def attachment_assets[BodyT](plan: PlanResult[BodyT] | None) -> tuple[Asset, ...]:
    """The assets a plan expects to be uploaded, excluding ones already served by URL."""
    if plan is None:
        return ()
    assets = tuple(
        asset
        for scene_asset in plan.scene.assets
        if (asset := plan.asset(scene_asset.key)) is not None and asset.url is None
    )

    _check_uploads(assets, ())
    return assets


def _check_uploads(assets: Sequence[Asset], additional: Sequence[discord.File]) -> None:
    count = len(additional) + len(assets)
    if count > LIMITS.attachments:
        message = f"a Discord message carries at most {LIMITS.attachments} attachments, not {count}"
        raise LimitViolationError([message])
    names = {file.filename for file in additional}
    for asset in assets:
        if asset.name.startswith("SPOILER_SPOILER_"):
            # discord.File collapses repeated prefixes, breaking the scene's attachment:// URL.
            message = f"Discord attachment {asset.name!r} must use at most one SPOILER_ filename prefix"
            raise LayoutInvariantError(message)
        if asset.name in names:
            message = f"different attachments share filename {asset.name!r}; give them distinct filename= values"
            raise LayoutInvariantError(message)
        names.add(asset.name)


def files_for(assets: Sequence[Asset], *, additional: Sequence[discord.File] = ()) -> list[discord.File]:
    """Append fresh uploads to host files after checking capacity and asset filename references."""
    _check_uploads(assets, additional)
    files: list[discord.File] = []
    try:
        files.extend(discord.File(io.BytesIO(asset.read()), filename=asset.name) for asset in assets)
    except BaseException:
        for file in files:
            file.close()
        raise
    return [*additional, *files]
