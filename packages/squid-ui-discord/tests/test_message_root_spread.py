"""One message root can spread a crowded component over several Discord messages.

Every test mounts the same component under a reduced component limit, so its document
needs two or three messages. Recorded message and interaction calls stand in for Discord.
"""

import asyncio
from dataclasses import replace
from typing import Any, override

import anyio
import discord
import pytest

import squid_ui as sl
from squid_ui import Component, PressEvent, state
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.delivery import (
    DeliveryResult,
    MessageDestination,
    handle_for,
    handle_for_original,
    handle_from,
)
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.messages.reconciliation import _Update
from squid_ui.ext.discord.primitives import Button, Row
from squid_ui.ext.discord.target import DISCORD_V2_DPY27
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import interaction_harness, message_harness, payload_texts
from squid_ui.presentation_state import RegionLayoutUpdate
from squid_ui.profiling import NOOP_OPERATION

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
            sl.paragraph(self.title, key="title"),
            Row((Button(label="Rename", on_click=self.rename, key="rename"),)),
            *(sl.paragraph(f"Note {index}", key=f"note-{index}") for index in range(self.notes)),
            sl.paragraph(f"count: {self.count}", key="count"),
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


async def test_a_single_message_in_a_spread_commits_the_exact_plan() -> None:
    root = MessageRoot(Panel(), access=Everyone(), timeout=None, target=DISCORD_V2_DPY27, max_messages=3)
    delivery = Delivery()

    await root.send(delivery.destination)

    assert len(delivery.sent) == 1
    assert root.plan is not None
    assert root._presenter.publication.plans.exact.committed is root.plan


async def test_a_single_message_root_still_fails_to_lay_out() -> None:
    root = MessageRoot(Panel(), access=Everyone(), timeout=None, target=TARGET)

    with pytest.raises(sl.errors.LayoutError):
        await root.send(Delivery().destination)


async def test_a_continuation_press_cannot_supply_the_first_message_address() -> None:
    delivery = Delivery()

    async def unwaited(payload: MessagePayload) -> DeliveryResult:
        return replace(await delivery.destination(payload), message=None)

    root = MessageRoot(Panel(), access=Everyone(), timeout=None, target=TARGET, max_messages=3)
    await root.send(unwaited)
    assert root.address is None
    await root.dispatch("inc", press_from(delivery, 1))
    assert root.address is None
    await root.dispatch("rename", press_from(delivery, 0))
    assert root.address is not None
    assert root.address.message_id == delivery.messages[0].id


async def test_a_press_edits_only_the_message_it_changed_and_answers_through_it() -> None:
    delivery = Delivery()
    root, _ = await mounted(delivery)
    primary = root._presenter.publication.view
    old_continuation = root._presenter.publication.continuations[0].view
    interaction = press_from(delivery, 1)

    await root.dispatch("inc", interaction)

    # The press's own response edited its message; the first message was left alone.
    assert len(interaction.response.edit_message.records) == 1
    continuation = interaction.response.edit_message.records[0].kwargs["view"]
    assert payload_texts(continuation) == ["count: 1"]
    assert delivery.messages[0].edits == []
    assert interaction.deferrals == []
    assert root._presenter.publication.view is primary
    assert root._presenter.publication.continuations[0].view is continuation
    assert old_continuation is not None and old_continuation.is_finished()


async def test_a_press_that_changes_another_message_edits_it_and_is_acknowledged() -> None:
    delivery = Delivery()
    root, _ = await mounted(delivery)
    interaction = press_from(delivery, 0)

    # The pressed control is drawn on the second message; only the press arrives from the first.
    await root.dispatch("inc", interaction)

    assert delivery.texts(1) == ["count: 1"]
    assert interaction.response.edit_message.records == []
    assert len(interaction.deferrals) == 1


async def test_controls_on_a_message_that_was_not_rewritten_keep_working() -> None:
    delivery = Delivery()
    root, panel = await mounted(delivery)
    untouched = root._presenter.publication.continuations[0].generation
    await root.dispatch("rename", press_from(delivery, 0), generation=root.generation)
    assert root.generation != untouched

    # The second message still shows controls from the first render.
    await root.dispatch("inc", press_from(delivery, 1), generation=untouched)

    assert panel.count == 1


async def test_old_controls_are_current_only_on_the_message_that_kept_them() -> None:
    delivery = Delivery()
    root, panel = await mounted(delivery)
    generation = root.generation

    panel.title = "Updated"
    await root.refresh()
    assert root.generation != generation
    assert not delivery.messages[1].edits

    stale = press_from(delivery, 0)
    await root.dispatch("rename", stale, generation=generation)
    assert panel.title == "Updated"
    assert len(stale.deferrals) == 1

    await root.dispatch("inc", press_from(delivery, 1), generation=generation)
    assert panel.count == 1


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


async def test_finishing_disables_the_controls_of_every_message() -> None:
    delivery = Delivery()
    root, _ = await mounted(delivery)

    await root.finish()

    for index in (0, 1):
        view = delivery.messages[index].edits[-1].kwargs["view"]
        assert all(item.disabled for item in view.walk_children() if hasattr(item, "disabled"))


async def test_a_message_that_could_not_be_sent_arrives_with_the_next_press() -> None:
    delivery = Delivery(follow_ups=False)
    root, _ = await mounted(delivery)
    assert len(delivery.sent) == 1
    assert root._presenter.publication.stale == {1}
    interaction = press_from(delivery, 0)
    interaction.followup.send.return_value = delivery.messages[1]

    await root.dispatch("rename", interaction)

    assert len(interaction.followup.send.records) == 1
    assert root._presenter.publication.stale == frozenset()


async def test_an_unreachable_message_goes_stale_and_is_repainted_when_pressed() -> None:
    delivery = Delivery()
    root, panel = await mounted(delivery)
    root._presenter.publication.first.handle = None  # as for an ephemeral first message nobody pressed for 15 minutes

    await root.dispatch("rename", press_from(delivery, 1))

    assert panel.title == "Renamed"
    assert root._presenter.publication.stale == {0}

    # A press on the stale message repaints it instead of acting on what it no longer shows.
    interaction = press_from(delivery, 0)
    await root.dispatch("rename", interaction, generation=root.generation)

    assert len(interaction.deferrals) == 1
    assert payload_texts(interaction.followup.edit_message.records[0].kwargs["view"]) == ["Renamed", "Note 0"]
    assert root._presenter.publication.stale == frozenset()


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

    await root.dispatch("inc", press_from(delivery, 1), generation=continuation.generation)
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
    await root.dispatch("rename", press, generation=primary.generation)

    assert panel.title == "Updated"
    assert root.plan is not adopted
    assert not root._presenter.publication.stale
    assert delivery.texts(1) == ["count: 7"]


async def test_a_press_renews_the_credentials_that_delete_its_message() -> None:
    delivery = Delivery()
    root, panel = await mounted(delivery)
    grown = press_from(delivery, 1)
    panel.notes = 6
    await root.refresh(grown)
    third = root._presenter.publication.continuations[1]
    # The follow-up's own token has expired; a later press on the message still reaches it.
    grown.expired = True
    assert third.message_id is not None
    press = interaction_harness(message_id=third.message_id)
    await root.dispatch("inc", press)

    panel.notes = 1
    await root.refresh(press_from(delivery, 0))

    assert len(press.deletions) == 1
    assert grown.deletions == []


async def test_editing_another_ephemeral_message_acknowledges_before_the_webhook_write() -> None:
    delivery = Delivery()
    credentials = [interaction_harness(message_id=message.id) for message in delivery.messages]

    async def send(payload: MessagePayload) -> DeliveryResult:
        index = len(delivery.sent)
        delivery.sent.append(payload)
        credential = credentials[index]
        await credential.response.defer(thinking=True, ephemeral=True)
        return DeliveryResult(
            delivery.messages[index], handle_for_original(credential, mode=payload.mode), follow_up=send
        )

    root = MessageRoot(Panel(), access=Everyone(), timeout=None, target=TARGET, max_messages=3)
    await root.send(send)
    interaction = press_from(delivery, 0)

    async def edit_other(**kwargs: Any) -> None:
        assert interaction.response.is_done(), "the source click must be answered before editing another message"

    credentials[1].edit_original_response.callback = edit_other
    await root.dispatch("inc", interaction)

    assert len(interaction.deferrals) == 1
    assert len(credentials[1].edit_original_response.records) == 1
    assert interaction.response.edit_message.records == []


async def test_unreachable_spread_commits_for_recovery_without_claiming_a_write() -> None:
    delivery = Delivery()
    root, panel = await mounted(delivery)
    root._presenter.publication.first.handle = None
    for slot in root._presenter.publication.continuations:
        slot.handle = None
    panel.title = "Changed while unreachable"
    panel.count = 7

    candidate = root._presenter.stage()
    with root._presenter.publication.attempt(candidate):
        with root._presenter.publication.delivery(candidate, NOOP_OPERATION) as reconciliation:
            outcome = await reconciliation.update(_Update(), ephemeral=root.ephemeral, max_messages=root.max_messages)
        assert outcome.committable
        assert outcome.written == frozenset()
        assert outcome.missed == {0, 1}
        assert not outcome.interaction_written
        root._presenter.publication.commit(candidate, outcome)

    assert root._presenter.publication.stale == {0, 1}
    assert root.pending
    # The next press repairs what its reader sees, without applying that stale action.
    interaction = press_from(delivery, 1)
    await root.dispatch("inc", interaction, generation=root.generation)
    assert panel.count == 7
    assert root._presenter.publication.stale == {0}
    assert len(interaction.deferrals) == 1
    assert "count: 7" in payload_texts(interaction.followup.edit_message.records[0].kwargs["view"])


async def test_a_press_renews_primary_delete_authority_too() -> None:
    delivery = Delivery()
    root, _ = await mounted(delivery)
    old = press_from(delivery, 0)
    root._presenter.publication.first.handle = None
    handle = handle_from(old)
    assert handle is not None
    root._presenter.publication.first.renew(handle)
    old.expired = True
    fresh = press_from(delivery, 0)

    await root.dispatch("rename", fresh)
    await root.dismiss()

    assert len(fresh.deletions) == 1
    assert old.deletions == []


async def test_cancelled_follow_up_keeps_the_first_send_for_refresh() -> None:
    delivery = Delivery()
    root = MessageRoot(Panel(), access=Everyone(), timeout=None, target=TARGET, max_messages=3)
    with anyio.CancelScope() as scope:

        async def follow_up(payload: MessagePayload) -> DeliveryResult:
            if not scope.cancel_called:
                scope.cancel()
                await anyio.sleep_forever()
            return await delivery.destination(payload)

        async def first(payload: MessagePayload) -> DeliveryResult:
            return replace(await delivery.destination(payload), follow_up=follow_up)

        await root.send(first)

    assert scope.cancelled_caught
    assert len(delivery.sent) == 1
    assert root.plan is None
    assert root._presenter.publication.stale == {0, 1}

    await root.refresh()

    assert len(delivery.sent) == 2
    assert root.plan is not None
    assert not root._presenter.publication.stale
    assert delivery.texts(1) == ["count: 0"]


@pytest.mark.parametrize("regrow", [False, True])
async def test_cancelled_continuation_deletion_is_retried_before_position_reuse(regrow: bool) -> None:
    delivery = Delivery()
    root, panel = await mounted(delivery, notes=6)
    publication = root._presenter.publication
    last = publication.messages[2]
    adopted = root.plan
    handle = last.delete_handle
    assert handle is not None

    with anyio.CancelScope() as scope:

        class InterruptedDelete:
            async def delete(self) -> None:
                scope.cancel()
                await anyio.sleep_forever()

        last.delete_handle = InterruptedDelete()
        panel.notes = 1
        await root.refresh()

    assert scope.cancelled_caught
    assert root.plan is adopted
    assert publication.messages[-1] is last and last.sent and last.retiring
    last.delete_handle = handle
    if regrow:
        panel.notes = 6

    if regrow:
        await root.refresh()
    else:
        # A click from the retiring message repairs delivery before looking up its control.
        press = press_from(delivery, 2)
        await root.dispatch("inc", press, generation=last.generation)
        assert panel.count == 0
        assert len(press.deferrals) == 1

    assert len(delivery.messages[2].deletions) == 1
    assert not publication.stale
    assert len(publication.messages) == (3 if regrow else 2)
    if regrow:
        assert publication.messages[2].message_id == delivery.messages[3].id
