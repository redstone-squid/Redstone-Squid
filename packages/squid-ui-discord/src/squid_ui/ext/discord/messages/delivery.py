"""Deliver staged generations and manage the edit authority of one Discord root.

The presenter serializes writes with its render lock. Publication records which
messages made it to Discord, including partial writes and interrupted sends.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import discord
from squid_ui.ext.discord import delivery as deliver
from squid_ui.ext.discord import live
from squid_ui.ext.discord.acknowledgement import EDIT_WINDOW, interaction_age
from squid_ui.ext.discord.messages.candidates import _Candidate, _PlanEnvironment, _RenewalBinding
from squid_ui.ext.discord.messages.contracts import ExpiryPolicy, MessageAddress, MessageRootStatus, RenewEphemeral
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.messages.publication import _MessagePublication
from squid_ui.ext.discord.messages.reconciliation import (
    _acknowledge,
    _DeliveryReport,
    _Renewal,
    _Send,
    _Terminal,
    _Update,
)
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.profiling import NOOP_OPERATION, OperationRecorder, PresentationStatus

if TYPE_CHECKING:
    from squid_ui.ext.discord.messages.root import AnyMessageRoot

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Presentation:
    """What presenting one candidate did: its status, whether the interaction's own edit
    answered the press, and the result a first send's destination returned."""

    status: PresentationStatus
    interaction_written: bool = False
    sent: deliver.DeliveryResult | None = None


class _MessageDelivery[RenderTargetT: DiscordTarget]:
    def __init__(self, root: AnyMessageRoot, environment: Callable[[], _PlanEnvironment]) -> None:
        self.root = root
        self.publication = _MessagePublication[RenderTargetT](
            root.id,
            root.runtime,
            environment=environment,
            remaining_timeout=self.remaining_timeout,
            committed=root._note_render_commit,
            presented=lambda: root._hooks.notify_presented(root),
            track=lambda: live.track(root),
        )
        # The initial send and each accepted click move this; unattended refreshes do not.
        self.active = root._born
        """When the root was last used, which its idle timeout counts from."""
        self._authorized = root._born
        """When Discord created the interaction that last reached the root, which its edit window counts from."""
        self.ephemeral: bool | None = None
        """Whether the delivered message is visible only to its recipient; None before delivery."""
        self.address: MessageAddress | None = None
        self._warned: deliver.EditHandle | None = None
        self._queued: deliver.EditHandle | None = None

    @property
    def writable(self) -> bool:
        handle = self.publication.first.handle
        return handle is not None and not handle.expired()

    def remaining_timeout(self) -> float | None:
        if self.root.timeout is None:
            return None
        now = self.root.clock()
        remaining = self.root.timeout - (now - self.active)
        handle = self.publication.first.handle
        if self.root.timeout <= EDIT_WINDOW and handle is not None and not handle.permanent:
            # Leave time for the edit that shows the root has expired.
            remaining = min(remaining, EDIT_WINDOW - self.root.discord_latency - (now - self._authorized))
        return max(0.0, remaining)

    def touch(self, interaction: discord.Interaction | None = None) -> None:
        """Restart the idle timeout for a send or an accepted interaction."""
        self.active = self.root.clock()
        self._authorized = self.active - interaction_age(interaction)
        if self.publication.view is not None:
            # The first message's view times this root out. discord.py restarts its timer only
            # for presses on that view, and only with the time that was left when it was drawn.
            self.publication.view.timeout = self.remaining_timeout()

    def note_address(self, message: discord.Message | None) -> None:
        """An unwaited send may only learn the first message address from a later press."""
        if message is None or self.address is not None or self.publication.index_of(message.id) != 0:
            return
        self.publication.first.message_id = message.id
        self.address = MessageAddress(
            message_id=message.id,
            channel_id=message.channel.id,
            guild_id=None if message.guild is None else message.guild.id,
            jump_url=message.jump_url,
            ephemeral=message.flags.ephemeral,
        )

    def message_index(self, interaction: discord.Interaction) -> int:
        """Which of the root's messages a press came from; 0 is the first."""
        message = interaction.message
        return self.publication.index_of(None if message is None else message.id)

    def update_from(self, interaction: discord.Interaction, *, resumed: bool) -> _Update:
        """Pair the interaction handle with its message. A resumed press came from a separate prompt."""
        through = None if resumed else deliver.handle_from(interaction)
        return _Update(through, self.message_index(interaction), interaction)

    def renew(self, interaction: discord.Interaction, *, resumed: bool = False) -> None:
        update = self.update_from(interaction, resumed=resumed)
        if update.through is not None:
            self.publication.messages[update.source].renew(update.through)

    def adopt(self, handle: deliver.EditHandle) -> bool:
        """Adopt first-message authority and report whether to restore the application."""
        if self.root.finished:
            message = f"mount {self.root.id} has already finished"
            raise RuntimeError(message)
        if handle.expired():
            message = "cannot adopt an expired edit handle"
            raise deliver.StaleHandleError(message)
        if not self.publication.first.adopt(handle):
            return False
        if handle.permanent:
            self.ephemeral = False
        return self.publication.status is MessageRootStatus.RENEWAL_ARMED

    def accept_renewal(
        self, interaction: discord.Interaction, binding: _RenewalBinding, generation: int | None
    ) -> deliver.EditHandle | None:
        source = deliver.handle_from(interaction)
        if (
            source is None
            or source.expired()
            or self.root.finished
            or not self.publication.can_renew(binding, generation)
        ):
            return None
        # A failed restore stays armed with the fresh handle for another attempt.
        self.publication.first.renew(source)
        return source

    def wall_clock(self) -> datetime:
        """The scheduler's clock, which tests drive to reach expiry deterministically."""
        return datetime.now(UTC) if self.root.scheduler is None else self.root.scheduler.clock()

    def _should_arm_expiry(self, handle: deliver.EditHandle, now: datetime) -> bool:
        """Whether current delivery and timeout facts permit this handle's policy UI."""
        policy = self.root.expiry
        if (
            policy is None
            or self.root.finished
            or self.publication.status is not MessageRootStatus.ACTIVE
            or self.publication.plan is None
            or handle is not self.publication.first.handle
            or handle.permanent
            or handle.expires_at is None
            or (isinstance(policy, RenewEphemeral) and self.ephemeral is not True)
        ):
            return False
        remaining = (handle.expires_at - now).total_seconds()
        timeout = self.remaining_timeout()
        return remaining <= policy.warning and (timeout is None or timeout > remaining)

    def queue_expiry(self, now: datetime) -> bool:
        """Schedule one warning per handle while it stays in the warning window."""
        handle = self.publication.first.handle
        if handle is None or not self._should_arm_expiry(handle, now):
            self.clear_expiry()
            return False
        if self._warned is handle:
            return False
        self._warned = self._queued = handle
        return True

    def clear_expiry(self) -> None:
        self._warned = self._queued = None

    def take_expiry(self) -> ExpiryPolicy | None:
        """Recheck the queued handle under the render lock before changing the screen."""
        requested, self._queued = self._queued, None
        if requested is None or not self._should_arm_expiry(requested, self.wall_clock()) or requested.expired():
            return None
        return self.root.expiry

    async def repaint(self, payload: MessagePayload, update: _Update) -> deliver.EditHandle | None:
        """A temporary paint shares the first message's attachments and live generation."""
        if update.through is not None and update.source != 0:
            return None
        return await self.publication.first.write(payload, keep_attachments=True, through=update.through)

    def _sent(self, result: deliver.DeliveryResult) -> None:
        if result.handle is not None and result.handle.expires_at is not None:
            # Loading the screen already used part of the interaction's edit window.
            left = (result.handle.expires_at - self.wall_clock()).total_seconds()
            self._authorized = self.root.clock() - max(0.0, EDIT_WINDOW - left)
        self.ephemeral = result.ephemeral
        self.note_address(result.message)

    async def present(
        self,
        candidate: _Candidate[RenderTargetT],
        intent: _Send | _Update | _Terminal | _Renewal,
        *,
        profile: OperationRecorder,
    ) -> _Presentation:
        """Publish after delivery. Terminal edits leave the closing root unmodified."""
        with self.publication.attempt(candidate):
            if candidate.drawn is None:
                with profile.span("suppress"):
                    self.publication.suppress(candidate, profile)
                return _Presentation(PresentationStatus.UNCHANGED)
            try:
                with self.publication.delivery(candidate, profile) as reconciliation:
                    if isinstance(intent, _Send):
                        report = await reconciliation.send(intent.destination, self._sent)
                    else:
                        report = await reconciliation.update(
                            intent, ephemeral=bool(self.ephemeral), max_messages=self.root.max_messages
                        )
            except deliver.DeliveryAbandoned:
                logger.debug("mount %s was not delivered: the message_destination abandoned it", self.root.id)
                report = _DeliveryReport(committable=False, written=frozenset(), interaction_written=False)
            except Exception:
                with profile.span("rollback"):
                    self.publication.discard(candidate)
                raise
            if not report.committable:
                with profile.span("rollback"):
                    self.publication.discard(candidate)
                return _Presentation(PresentationStatus.ABANDONED)
            if not isinstance(intent, _Terminal):
                with profile.span("commit"):
                    self.publication.commit(candidate, report)
            return _Presentation(PresentationStatus.WRITTEN, report.interaction_written, report.sent)

    async def present_terminal(
        self,
        candidate: _Candidate[RenderTargetT] | None,
        *,
        delete: bool,
        interaction: discord.Interaction | None,
    ) -> None:
        """Delete the messages, or show the closing root's terminal view without adopting it."""
        try:
            if delete:
                await self.publication.trim(0)
            elif candidate is not None:
                source = 0 if interaction is None else self.message_index(interaction)
                presented = await self.present(candidate, _Terminal(interaction, source), profile=NOOP_OPERATION)
                if interaction is not None and not presented.interaction_written:
                    await _acknowledge(interaction)
        except discord.NotFound:
            pass

    def close(self) -> None:
        self.clear_expiry()
        self.publication.close()
