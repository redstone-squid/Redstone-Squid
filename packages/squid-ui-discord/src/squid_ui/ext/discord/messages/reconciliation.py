"""Reconcile a drawn candidate with its Discord messages in delivery order."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import discord
from squid_ui.ext.discord import delivery as deliver
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.messages.candidates import _Candidate, _DispatchProfile
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.profiling import OperationRecorder

if TYPE_CHECKING:
    from squid_ui.ext.discord.messages.publication import _MessagePublication


async def _acknowledge(
    interaction: discord.Interaction,
    *,
    profile: _DispatchProfile | None = None,
    source: str = "framework",
) -> bool:
    """Defer an unanswered interaction, reporting whether this call answered it."""
    deferred = False
    if not interaction.response.is_done():
        try:
            await interaction.response.defer()
        except discord.InteractionResponded:
            pass
        except discord.HTTPException as error:
            # Discord can accept an in-flight handler response before discord.py
            # marks it done. Losing that race must not cancel the handler's task group.
            if error.code != 40060:
                raise
        else:
            deferred = True
    if profile is not None:
        profile.acknowledge(source if deferred else "action")
    return deferred


@dataclass(frozen=True, slots=True)
class _Send:
    destination: deliver.MessageDestination


@dataclass(frozen=True, slots=True)
class _Update:
    through: deliver.EditHandle | None = None
    source: int = 0
    interaction: discord.Interaction | None = None


@dataclass(frozen=True, slots=True)
class _Terminal:
    interaction: discord.Interaction | None
    source: int


class _Renewal:
    """Replace controls while preserving attachments until authority is renewed."""


@dataclass(frozen=True, slots=True)
class _DeliveryReport:
    """Which messages delivery wrote or missed, and whether it answered the press.

    Message 0 is the first message. A spread can be adopted even if no message was
    reachable, so publication can track stale messages for repair. `sent` is what a
    destination returned for a root's first send.
    """

    committable: bool
    written: frozenset[int]
    interaction_written: bool
    missed: frozenset[int] = frozenset()
    sent: DeliveryResult | None = None


class _MessageReconciliation[RenderTargetT: DiscordTarget]:
    """Track confirmed and in-flight writes until publication can adopt the candidate."""

    def __init__(
        self,
        publication: _MessagePublication[RenderTargetT],
        candidate: _Candidate[RenderTargetT],
        profile: OperationRecorder,
    ) -> None:
        assert candidate.drawn is not None
        self.publication = publication
        self.candidate = candidate
        self.drawn = candidate.drawn
        self.profile = profile
        self.written: set[int] = set()
        self.writing: int | None = None

    def _completed(self, *, written: bool) -> None:
        if written:
            assert self.writing is not None
            self.written.add(self.writing)
        self.writing = None

    async def send(
        self, destination: deliver.MessageDestination, accepted: Callable[[DeliveryResult], None]
    ) -> _DeliveryReport:
        destination_type = f"{type(destination).__module__}.{type(destination).__qualname__}"
        with self.profile.span("discord_write", attributes={"message_destination": destination_type}):
            sent = await destination(self.drawn[0].payload)
        self.publication.first.take(sent)
        self.publication.follow_up = sent.follow_up
        self.written.add(0)
        accepted(sent)
        await self._send_missing(interaction=None, ephemeral=bool(sent.ephemeral))
        return _DeliveryReport(
            committable=True,
            written=frozenset(self.written),
            interaction_written=False,
            missed=frozenset(range(len(self.drawn))) - self.written,
            sent=sent,
        )

    async def update(
        self,
        intent: _Update | _Terminal | _Renewal,
        *,
        ephemeral: bool,
        max_messages: int,
    ) -> _DeliveryReport:
        match intent:
            case _Update(through, source, interaction):
                pass
            case _Terminal(interaction, source):
                through = None if interaction is None else deliver.handle_from(interaction)
            case _Renewal():
                through, source, interaction = None, 0, None
        keep_attachments = isinstance(intent, _Terminal | _Renewal)
        if not self.publication.needs_spread_delivery(self.candidate, max_messages=max_messages):
            self.writing = 0
            handle = await self.publication.first.write(
                self.drawn[0].payload, keep_attachments=keep_attachments, through=through, profile=self.profile
            )
            self._completed(written=handle is not None)
            return _DeliveryReport(
                committable=handle is not None,
                written=frozenset(self.written),
                interaction_written=handle is not None and handle is through,
            )

        # Answer the press before editing siblings. Follow-ups require an acknowledged interaction.
        needed = (
            (True,) * len(self.drawn) if isinstance(intent, _Terminal) else self.publication.needs_write(self.candidate)
        )
        answered = False
        for index in sorted(range(len(needed)), key=lambda index: index != source):
            if not needed[index] or index >= len(self.publication.messages):
                continue
            message = self.publication.messages[index]
            if not message.sent or message.retiring:
                continue
            own = through if index == source else None
            if own is None and interaction is not None:
                await _acknowledge(interaction)
            self.writing = index
            handle = await message.write(
                self.drawn[index].payload, keep_attachments=keep_attachments, through=own, profile=self.profile
            )
            self._completed(written=handle is not None)
            answered = answered or (handle is not None and handle is through)
        if interaction is not None and (
            len(self.publication.messages) > len(self.drawn) or self.publication.messages[-1].retiring
        ):
            await _acknowledge(interaction)
        await self.publication.trim(len(self.drawn))
        await self._send_missing(interaction=interaction, ephemeral=ephemeral)
        # A spread adopts its plan even when none of its messages could be reached.
        missed = frozenset(index for index, required in enumerate(needed) if required and index not in self.written)
        return _DeliveryReport(
            committable=True, written=frozenset(self.written), interaction_written=answered, missed=missed
        )

    async def _send_missing(self, *, interaction: discord.Interaction | None, ephemeral: bool) -> None:
        """Send missing continuations in reading order, stopping at the first missed send."""
        for index in range(1, len(self.drawn)):
            if index < len(self.publication.messages) and self.publication.messages[index].sent:
                continue
            destination = self.publication.follow_up
            if interaction is not None and not interaction.is_expired():
                if not interaction.response.is_done():
                    await _acknowledge(interaction)
                destination = deliver.respond_to(interaction, ephemeral=ephemeral, wait=True)
            self.writing = index
            written = await self.publication.create(index, self.drawn[index].payload, destination)
            self._completed(written=written)
            if not written:
                break
