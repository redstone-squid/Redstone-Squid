"""The Discord consent gate: ask first, then continue the requested action.

Commands can await a prompt; an active panel instead resumes through a continuation so other
presses remain available while the reader decides.
"""

from dataclasses import dataclass
from typing import Any, override
from uuid import UUID

import pytest
from whenever import Instant

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.accounts.link_confirmation import (
    LinkConfirmation,
    request_link_confirmation,
)
from squid.core.accounts.application import AccountService
from squid.core.accounts.domain import (
    PRIVACY_NOTICE_VERSION,
    IdentityProvider,
    LinkPreview,
    PrivacyNoticeReceipt,
)
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.i18n import localized_document
from squid_i18n import md
from squid_ui.content.text import NEUTRAL
from squid_ui.ext.discord import (
    ActionEvent,
    Cancelled,
    MessageRoot,
    PressEvent,
    Request,
    ResponseSpec,
    Screen,
    ScreenCancelReason,
    SessionKey,
    SessionSpec,
    primitives,
)
from squid_ui.ext.discord.testing import (
    ContextHarness,
    MessageHarness,
    interaction_harness,
    press_label,
)
from squid_ui.testing import RecordingResponder, press
from tests.support.discord import make_layout_bot
from tests.support.services import bot_application

AFTER_CUTOFF = Instant.from_utc(2026, 8, 5)
USER_ID = 123
JAVA_UUID = UUID("11111111-1111-1111-1111-111111111111")


def discord_account(*, account_id: int = 7, consented: bool) -> Account:
    return Account(
        id=account_id,
        created_at=AFTER_CUTOFF,
        identities=(AccountIdentity.discord(USER_ID),),
        consent=PrivacyNoticeReceipt(PRIVACY_NOTICE_VERSION, AFTER_CUTOFF) if consented else None,
    )


@dataclass(frozen=True)
class IdentityCreation:
    provider: IdentityProvider
    subject: str
    consent: PrivacyNoticeReceipt | None


class AccountRecorder(AccountService):
    def __init__(self, existing: Account | None) -> None:
        self.existing = existing
        self.identity_reads: list[tuple[IdentityProvider, str]] = []
        self.identity_creations: list[IdentityCreation] = []

    @override
    async def get_account_by_identity(self, provider: IdentityProvider, subject: str) -> Account | None:
        self.identity_reads.append((provider, subject))
        return self.existing

    @override
    async def get_or_create_identity(
        self, provider: IdentityProvider, subject: str, *, consent: PrivacyNoticeReceipt | None = None
    ) -> Account:
        self.identity_creations.append(IdentityCreation(provider, subject, consent))
        return discord_account(consented=True)


def make_accounts(existing: Account | None) -> AccountRecorder:
    return AccountRecorder(existing)


def make_context(accounts: AccountRecorder | None = None) -> Any:
    """A prefix/hybrid context with recording message delivery, whose bot serves `accounts`."""
    bot = make_layout_bot(application=bot_application(accounts=accounts)) if accounts else make_layout_bot()
    return ContextHarness(message=MessageHarness(message_id=1), bot=bot, user_id=USER_ID).source


async def gate(source: Any) -> Request[Any]:
    """The request a command hands the gate."""
    return await sd.request(source)


async def test_cancel_and_privacy_never_record_consent() -> None:
    cancel_prompt = LinkConfirmation.from_preview(user_id=USER_ID, preview=LinkPreview(JAVA_UUID, "Notch"))
    async with sd.testing.stage(cancel_prompt, user_id=USER_ID) as staged:
        await staged.press("Cancel")
        outcome = await cancel_prompt.wait()
        assert outcome == Cancelled(ScreenCancelReason.USER)
        assert cancel_prompt.consent is None
        assert staged.root.finished

    privacy_prompt = LinkConfirmation.from_preview(user_id=USER_ID, preview=LinkPreview(JAVA_UUID, "Notch"))
    privacy_responder = RecordingResponder()
    await press(privacy_prompt, "Privacy notice", responder=privacy_responder)

    assert privacy_prompt.consent is None
    assert privacy_prompt.outcome is None
    assert privacy_responder.notices == [
        (md(localized_document("privacy", None)).document(NEUTRAL).content, ui.interactions.Visibility.PRIVATE)
    ]


async def test_requested_operation_creates_account_without_prompting() -> None:
    accounts = make_accounts(None)
    ctx = make_context(accounts)
    assert await ensure_account(await gate(ctx)) == 7
    assert accounts.identity_creations == [IdentityCreation(IdentityProvider.DISCORD, str(USER_ID), None)]
    ctx.send.assert_not_awaited()


class _Gate(Screen):
    """A panel that asks for consent and keeps answering presses while the notice is up."""

    policy = ResponseSpec(session=SessionSpec("gate"), timeout=None)

    presses: int = ui.state(default=0)
    granted: bool = ui.state(False)
    abandoned: int = ui.state(default=0)

    @override
    def render(self) -> Any:
        return [
            primitives.Text(f"{self.presses}"),
            primitives.Row(
                (
                    primitives.Button("ask", self._ask, "ask"),
                    primitives.Button("count", self._count, "count"),
                )
            ),
        ]

    async def _ask(self, event: PressEvent) -> None:
        opened = await request_link_confirmation(
            event,
            user_id=USER_ID,
            preview=LinkPreview(JAVA_UUID, "Notch"),
            on_answer=self._answered,
            on_abandon=self._abandoned,
        )
        if not opened:
            await self._abandoned()

    async def _count(self, event: PressEvent) -> None:
        del event
        self.presses += 1

    async def _answered(self, event: ActionEvent, consent: PrivacyNoticeReceipt | None) -> None:
        self.granted = consent is not None

    async def _abandoned(self) -> None:
        self.abandoned += 1


def _clicked(client: Any, *, message_id: int) -> Any:
    """An interaction whose client carries the host the prompt opens through."""
    interaction = interaction_harness(USER_ID, message_id=message_id)
    interaction.client = client
    return interaction


def _prompt_of(panel: _Gate) -> MessageRoot | None:
    """A consent child has its own admission key and the parent's owned lifetime."""
    assert panel.opening is not None
    sessions = panel.opening.runtime.sessions.get(SessionKey.user("link-confirmation", USER_ID))
    return next(iter(sessions[0].message_roots), None) if sessions else None


@pytest.mark.parametrize("cause", ["closure", "cancel", "timeout", "parent-close"])
async def test_an_uncompleted_prompt_runs_cleanup_once(cause: str) -> None:
    panel = _Gate()
    async with sd.testing.stage(panel, user_id=USER_ID) as staged:
        await staged.press("ask")
        prompt = _prompt_of(panel)
        assert prompt is not None
        if cause == "cancel":
            await press_label(prompt, "Cancel", _clicked(staged.interaction.client, message_id=3))
        elif cause == "timeout":
            await prompt.handle_timeout()
        elif cause == "parent-close":
            await staged.root.finish()
        else:
            await prompt.finish()
        await prompt.finish()

        assert panel.abandoned == 1
        assert not panel.granted
