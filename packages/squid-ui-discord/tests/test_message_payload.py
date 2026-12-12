"""Outgoing payloads and transitions between classic and Components V2 messages.

The payload carries content, embeds, components, and assets together. Delivery checks that
combination against the message's current mode, even when no Discord message object was fetched.
"""

import io
from typing import Any

import discord
import pytest

import squid_ui.ext.discord
import squid_ui.ext.discord.durability
from squid_ui.content.assets import Asset, InlineAsset
from squid_ui.errors import LimitViolationError
from squid_ui.ext.discord import delivery
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.durability import DurableAddress
from squid_ui.ext.discord.limits import LIMITS
from squid_ui.ext.discord.messages.payload import MessageMode, MessageModeError, MessagePayload
from squid_ui.ext.discord.testing import message_harness

CLASSIC = MessageMode.CLASSIC
V2 = MessageMode.COMPONENTS_V2


def a_layout() -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.TextDisplay("hello"))
    return view


def an_asset(key: str = "report") -> Asset:
    return Asset(key, f"{key}.txt", "text/plain", InlineAsset(b"full report"))


def v2(view: discord.ui.LayoutView | None = None, *, assets: tuple[Asset, ...] = ()) -> MessagePayload:
    return MessagePayload.components_v2(a_layout() if view is None else view, assets=assets)


class TestCoherence:
    """Reject contradictory payload fields before delivery."""

    def test_components_v2_refuses_content_and_embeds(self) -> None:
        with pytest.raises(MessageModeError, match="cannot carry content"):
            MessagePayload(V2, content="hi", view=a_layout())

        with pytest.raises(MessageModeError, match="cannot carry embeds"):
            MessagePayload(V2, embeds=(discord.Embed(title="hi"),), view=a_layout())


class TestPayload:
    def test_files_are_repeatable_and_fresh_every_call(self) -> None:
        payload = v2(assets=(an_asset(),))

        first, second = payload.build_files(), payload.build_files()

        assert [file.filename for file in first] == ["report.txt"]
        assert first[0] is not second[0]
        assert first[0].fp.read() == second[0].fp.read() == b"full report"


class TestTransitions:
    """Mode changes must send the required fields or fail before making an HTTP request."""

    async def test_classic_to_v2_clears_the_legacy_fields(self) -> None:
        message = message_harness(components_v2=False)
        handle = delivery.handle_for(message)
        initial_mode = handle.mode
        assert initial_mode is CLASSIC

        await handle.write(v2())

        fields = message.edit.await_args.kwargs
        assert fields["content"] is None
        assert fields["embeds"] == []
        assert isinstance(fields["view"], discord.ui.LayoutView)
        assert handle.mode is V2

    async def test_v2_to_classic_is_refused_before_any_request(self) -> None:
        message = message_harness()
        handle = delivery.handle_for(message)

        with pytest.raises(MessageModeError, match="back off a sent message"):
            await handle.write(MessagePayload.classic(content="body"))

        message.edit.assert_not_awaited()

    async def test_a_refused_write_leaves_the_recorded_mode_alone(self) -> None:
        message = message_harness(components_v2=False)
        handle = delivery.handle_for(message)
        message.edit.error = sd.http_error()

        with pytest.raises(discord.HTTPException):
            await handle.write(v2())

        assert handle.mode is CLASSIC


class _Replyable:
    """A `Context`-shaped double that records exactly what was asked of Discord."""

    def __init__(self) -> None:
        self.interaction = None
        self.sent: dict[str, Any] = {}

    async def send(self, **fields: Any) -> Any:
        self.sent = fields
        return message_harness()


class TestDestinations:
    async def test_attachment_overflow_is_refused_before_discord_sees_it(self) -> None:
        ctx = _Replyable()
        assets = tuple(an_asset(f"report{index}") for index in range(LIMITS.attachments))

        with pytest.raises(LimitViolationError, match=f"not {LIMITS.attachments + 1}"):
            await delivery.reply_to(ctx, files=[discord.File(io.BytesIO(b"host"), filename="host.txt")])(
                v2(assets=assets)
            )

        assert ctx.sent == {}

    async def test_edit_to_runs_the_transition_matrix_for_the_message_it_edits(self) -> None:
        message = message_harness(components_v2=False)

        await delivery.edit_to(message)(v2())

        # The one transition with legacy fields to clear, chosen from the message's own flag.
        assert message.edit.await_args.kwargs["content"] is None
        assert message.edit.await_args.kwargs["embeds"] == []


class TestDurableMode:
    """The mode is recorded beside the address, so recovery does not have to re-derive it."""

    def test_the_mode_survives_a_durable_record_round_trip(self) -> None:
        address = DurableAddress(5, 99, mode=MessageMode.COMPONENTS_V2)
        record = squid_ui.ext.discord.durability.DurableMessageRootRecord(
            protocol=1,
            state=squid_ui.ext.discord.durability.MessageRootState(
                protocol=squid_ui.ext.discord.durability.MessageRootStateCodec.protocol,
                component_key="panel",
                component_version=1,
                components=(),
                presentation=squid_ui.ext.discord.durability.PresentationSnapshot({}, {}),
                target_fingerprint=squid_ui.ext.discord.DISCORD_V2_DPY27.fingerprint,
            ),
            address=address,
        )

        encoded = squid_ui.ext.discord.durability.DurableMessageRootCodec.dumps(record)
        assert '"state"' in encoded
        assert '"address"' in encoded
        assert '"snapshot"' not in encoded
        assert '"locator"' not in encoded

        restored = squid_ui.ext.discord.durability.DurableMessageRootCodec.loads(encoded)
        assert restored.address.mode is MessageMode.COMPONENTS_V2
