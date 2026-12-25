"""What to offer when a draft cannot be opened: retry, help, or deleting it."""

import logging
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, Self, override
from uuid import UUID

import squid_ui as ui
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.routes import AppRequest, ScreenUnavailable
from squid.core.errors import AuthorizationError, SquidError
from squid.core.i18n import tr
from squid.core.submissions.application import StoredDraft
from squid.core.submissions.application.drafts import draft_actor_id
from squid.core.submissions.errors import DraftAccessDeniedError, DraftNotFoundError
from squid_i18n import md_tr
from squid_ui.ext.discord import (
    PressEvent,
    ResponseSpec,
    Screen,
)

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


class DraftDeletion(ui.Reactive):
    """Ask before deleting a draft, then delete it with the presser's current authority.

    Pass `confirmation.pending` to `ScreenFrame(interrupt=...)` and show `failure` in the body.
    """

    failure: ui.TextLike | None = ui.state(None)

    def __init__(self, on_deleted: Callable[[], None]) -> None:
        self.confirmation = Confirmation()
        self._on_deleted = on_deleted

    def ask(self, draft: StoredDraft) -> None:
        name = draft_name(draft)
        self.failure = None
        self.confirmation.ask(
            tr(t"draft-recovery-delete = Delete draft"),
            (
                ui.paragraph(md_tr(t"draft-recovery-confirm = Permanently delete the answers and files in {name}?")),
                draft.edit_source is not None
                and ui.paragraph(tr(t"draft-recovery-published = Your published build will stay in the catalogue.")),
            ),
            confirm=tr(t"draft-recovery-delete = Delete draft"),
            note=tr(t"draft-recovery-final = This cannot be undone."),
            on_confirm=partial(self._delete, draft.snapshot.id),
        )

    async def _delete(self, draft_id: UUID, event: ui.ActionEvent[AppRequest]) -> None:
        await event.acknowledge()
        actor = await event.context.client.actors.resolve(event.context, refresh=True)
        try:
            await event.context.client.application_for(actor).submission_drafts.delete(draft_id)
        except DraftNotFoundError:
            pass  # It was already deleted elsewhere.
        except SquidError as error:
            self.failure = error.public_text()
            return
        except Exception:
            logging.getLogger(__name__).exception("Could not delete draft")
            self.failure = tr(t"draft-recovery-delete-failed = Could not delete this draft. Try again or get help.")
            return
        self._on_deleted()


def draft_name(draft: StoredDraft) -> str:
    return str(draft.snapshot.answers.get("display_name") or draft.snapshot.id)


def help_frame(name: str, draft_id: UUID, *actions: ui.semantic.Action) -> ScreenFrame[AppRequest]:
    """Text to paste when asking for help with a draft, and where to ask."""
    identifier = str(draft_id)
    return ScreenFrame(
        body=ui.paragraph(
            md_tr(t"draft-recovery-request = I need help with {name} on Discord. Draft ID: {identifier}")
        ),
        actions=(
            ui.link(
                tr(t"draft-recovery-community = Open community Discord"), "https://discord.gg/Khj8MyA", key="community"
            ),
            *actions,
        ),
    )


class DraftRecoveryScreen(Screen[None, Any, "RedstoneSquid"]):
    """Offer recovery without loading the form or its attachments."""

    policy = ResponseSpec(audience="personal")
    mode: Literal["retry", "help", "done"] = ui.state("retry")

    def __init__(self, draft_id: UUID, draft: StoredDraft | None, account_id: int) -> None:
        self.draft_id = draft_id
        self.draft = draft
        self.account_id = account_id
        self.deletion = DraftDeletion(self._deleted)

    @classmethod
    async def load(cls, request: AppRequest, draft_id: UUID) -> Self:
        actor = await request.client.actors.resolve(request)
        try:
            draft = await request.client.application_for(actor).submission_drafts.get_accessible(draft_id)
        except DraftNotFoundError, DraftAccessDeniedError:
            raise ScreenUnavailable(tr(t"navigation-draft-unavailable = That draft is unavailable.")) from None
        except AuthorizationError:
            raise
        except Exception:
            logging.getLogger(__name__).exception("Could not load draft recovery details")
            draft = None
        return cls(draft_id, draft, draft_actor_id(actor))

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        # The list and the panel both open this screen.
        from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
        from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen

        name = draft_name(self.draft) if self.draft is not None else str(self.draft_id)
        drafts = ui.action(
            tr(t"draft-recovery-list = My drafts"), SavedDraftsScreen.open_drafts.to(), key="drafts", in_place=True
        )
        if self.mode == "done":
            return ScreenFrame(body=ui.status(tr(t"draft-recovery-deleted = Draft deleted.")), actions=(drafts,))
        if self.mode == "help":
            return help_frame(name, self.draft_id, drafts)
        return ScreenFrame(
            body=(
                ui.paragraph(md_tr(t"draft-recovery-failed = Could not open {name}.")),
                self.deletion.failure is not None and ui.status(self.deletion.failure, tone=ui.Tone.DANGER),
            ),
            interrupt=self.deletion.confirmation.pending,
            actions=(
                ui.action(
                    tr(t"draft-recovery-retry = Try again"),
                    DraftEditorScreen.open_draft.to(draft_id=self.draft_id),
                    key="retry",
                    in_place=True,
                ),
                ui.action(tr(t"draft-recovery-help = Get help"), self._help, key="help"),
                self.draft is not None
                and self.draft.viewer(self.account_id).can_discard
                and ui.action(
                    tr(t"draft-recovery-delete = Delete draft"), partial(self._ask_delete, self.draft), key="delete"
                ),
                drafts,
            ),
        )

    async def _help(self, event: PressEvent[RedstoneSquid]) -> None:
        self.mode = "help"

    async def _ask_delete(self, draft: StoredDraft, event: PressEvent[RedstoneSquid]) -> None:
        self.deletion.ask(draft)

    def _deleted(self) -> None:
        self.mode = "done"
