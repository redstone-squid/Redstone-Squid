"""Pin that staging returns the root's own candidate type whatever the options."""

from typing import assert_type

from squid_ui.ext.discord.messages.candidates import _Candidate
from squid_ui.ext.discord.messages.root import MessageRoot
from squid_ui.ext.discord.target_types import ComponentsV2Target


async def staging(root: MessageRoot[ComponentsV2Target], preflight: bool, disabled: bool) -> None:
    assert_type(await root._presenter.stage_loaded(), _Candidate[ComponentsV2Target])
    assert_type(
        await root._presenter.stage_loaded(disabled=disabled, preflight=preflight), _Candidate[ComponentsV2Target]
    )
