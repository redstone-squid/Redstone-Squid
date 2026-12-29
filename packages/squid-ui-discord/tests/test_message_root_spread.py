"""One message root can spread a crowded component over several Discord messages.

Every test mounts the same component under a reduced component limit, so its document
needs two or three messages. Recorded message and interaction calls stand in for Discord.
"""

import asyncio
from dataclasses import replace
from typing import Any, override

import discord
import pytest

import squid_ui as ui
from squid_ui import Component, PressEvent, state
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.delivery import (
    DeliveryResult,
    MessageDestination,
    handle_for,
)
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.primitives import Button, Row
from squid_ui.ext.discord.target import DISCORD_V2_DPY27
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import interaction_harness, message_harness, payload_texts, press_label
from squid_ui.presentation_state import RegionLayoutUpdate

# A paragraph costs one component and a button row two, so a message holds four paragraphs.
TARGET = replace(DISCORD_V2_DPY27, limits=replace(DISCORD_V2_DPY27.limits, total_components=4))


class Panel(Component[ComponentsV2Target]):
    """Two paragraphs and a button, then `notes` paragraphs and a second button."""

    count: int = state(0)
    notes: int = state(1)
    title: str = state("Panel")

    @override
    def render(self) -> list[Any]:
        return [
            ui.paragraph(self.title, key="title"),
            Row((Button(label="Rename", on_click=self.rename, key="rename"),)),
            *(ui.paragraph(f"Note {index}", key=f"note-{index}") for index in range(self.notes)),
            ui.paragraph(f"count: {self.count}", key="count"),
            Row((Button(label="+1", on_click=self.increment, key="inc"),)),
        ]

    async def rename(self, event: PressEvent) -> None:
        self.title = "Renamed"

    async def increment(self, event: PressEvent) -> None:
        self.count += 1

    async def grow(self, event: PressEvent) -> None:
        self.notes += 3


class Delivery:
    """A destination that hands out message harnesses, first to last."""

    def __init__(self, *, follow_ups: bool = True) -> None:
        self.messages = [message_harness(message_id=100 + index) for index in range(4)]
        self.sent: list[MessagePayload] = []
        self._follow_ups = follow_ups

    @property
    def destination(self) -> MessageDestination:
        async def send(payload: MessagePayload) -> DeliveryResult:
            message = self.messages[len(self.sent)]
            self.sent.append(payload)
            return DeliveryResult(message, handle_for(message), follow_up=send if self._follow_ups else None)

        return send

    def texts(self, index: int) -> list[str]:
        """The texts message `index` shows: its last edit, or what it was sent with."""
        edits = self.messages[index].edits
        view = edits[-1].kwargs["view"] if edits else self.sent[index].view
        assert isinstance(view, discord.ui.LayoutView)
        return payload_texts(view)


async def mounted(delivery: Delivery, **state_values: Any) -> tuple[MessageRoot, Panel]:
    panel = Panel()
    for name, value in state_values.items():
        setattr(panel, name, value)
    root = MessageRoot(panel, access=Everyone(), timeout=None, target=TARGET, max_messages=3)
    await root.send(delivery.destination)
    return root, panel


def press_from(delivery: Delivery, index: int) -> Any:
    """An interaction pressed on message `index`."""
    return interaction_harness(message_id=delivery.messages[index].id)


async def test_a_crowded_render_is_sent_as_consecutive_messages() -> None:
    delivery = Delivery()

    root, _ = await mounted(delivery)

    assert len(delivery.sent) == 2
    assert delivery.texts(0) == ["Panel", "Note 0"]
    assert delivery.texts(1) == ["count: 0"]
    assert set(root.snapshot().handler_keys) == {"rename", "inc"}
    assert root.plan is not None
    assert all(not isinstance(update, RegionLayoutUpdate) for update in root.plan.session_updates)
    assert root.presentation.region_layout is not None


async def test_a_press_edits_only_the_message_it_changed_and_answers_through_it() -> None:
    delivery = Delivery()
    root, _ = await mounted(delivery)
    primary = root._presenter.publication.view
    old_continuation = root._presenter.publication.continuations[0].view
    interaction = press_from(delivery, 1)

    await press_label(root, "+1", interaction)

    # The press's own response edited its message; the first message was left alone.
    assert len(interaction.response.edit_message.records) == 1
    continuation = interaction.response.edit_message.records[0].kwargs["view"]
    assert payload_texts(continuation) == ["count: 1"]
    assert delivery.messages[0].edits == []
    assert interaction.deferrals == []
    assert root._presenter.publication.view is primary
    assert root._presenter.publication.continuations[0].view is continuation
    assert old_continuation is not None and old_continuation.is_finished()


async def test_growth_sends_another_message_and_shrinking_deletes_it() -> None:
    delivery = Delivery()
    root, panel = await mounted(delivery)
    interaction = press_from(delivery, 1)
    interaction.followup.send.return_value = delivery.messages[2]

    panel.notes = 6
    await root.refresh(interaction)

    assert len(root._presenter.publication.continuations) == 2
    assert len(interaction.followup.send.records) == 1

    panel.notes = 1
    await root.refresh(press_from(delivery, 0))

    assert len(root._presenter.publication.continuations) == 1
    # The third message was sent as a follow-up to the press, so that press deletes it.
    assert delivery.messages[1].deletions == []
    assert len(interaction.deletions) == 1


async def test_a_partial_write_keeps_the_last_confirmed_view_of_the_missed_message() -> None:
    delivery = Delivery()
    root, panel = await mounted(delivery)
    before = replace(root._presenter.publication.messages[0])
    root._presenter.publication.first.handle = None
    panel.title = "Updated"
    panel.count = 7

    interaction = press_from(delivery, 1)
    await root.refresh(interaction)

    primary, continuation = root._presenter.publication.messages
    assert primary.needs_repair
    assert primary.confirmed == before.confirmed
    assert primary.view is before.view
    assert primary.generation == before.generation
    assert not continuation.needs_repair
    assert continuation.generation != primary.generation
    assert payload_texts(interaction.response.edit_message.records[0].kwargs["view"]) == ["count: 7"]

    await press_label(root, "+1", press_from(delivery, 1), generation=continuation.generation)
    assert panel.count == 8
    assert root._presenter.publication.messages[0].needs_repair


@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError])
async def test_an_interrupted_spread_can_repair_a_message_already_written(
    monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    delivery = Delivery()
    root, panel = await mounted(delivery)
    adopted = root.plan
    before = replace(root._presenter.publication.messages[1])
    continuation = root._presenter.publication.continuations[0]
    delivery_type = type(continuation)
    write = delivery_type.write

    async def interrupted(self: Any, *args: Any, **kwargs: Any) -> Any:
        if self is continuation:
            raise error("interrupted continuation write")
        return await write(self, *args, **kwargs)

    panel.title = "Updated"
    panel.count = 7
    with monkeypatch.context() as patch:
        patch.setattr(delivery_type, "write", interrupted)
        with pytest.raises(error, match="interrupted continuation write"):
            await root.refresh()

    primary, later = root._presenter.publication.messages
    assert root.plan is adopted
    assert primary.needs_repair and later.needs_repair
    assert primary.view is not None and not primary.view.is_finished()
    assert later.view is before.view
    assert delivery.texts(0) == ["Updated", "Note 0"]

    press = press_from(delivery, 0)
    await press_label(root, "Rename", press, generation=primary.generation)

    assert panel.title == "Updated"
    assert root.plan is not adopted
    assert not root._presenter.publication.stale
    assert delivery.texts(1) == ["count: 7"]
