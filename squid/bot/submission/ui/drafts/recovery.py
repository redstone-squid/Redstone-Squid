"""What to offer when a draft cannot be opened: retry, help, or deleting it."""

import logging
from typing import TYPE_CHECKING, Any, Literal, Self, override
from uuid import UUID

import squid_ui as ui
from squid.bot.accounts.identity import ensure_account
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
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

router = AppRoutes()


class DraftRecoveryScreen(Screen[None, Any, "RedstoneSquid"]):
    """Offer recovery without loading the form or its attachments."""

    policy = ResponseSpec(audience="personal")
    mode: Literal["retry", "help", "done"] = ui.state("retry")
    notice: ui.TextLike | None = ui.state(None)

    def __init__(self, draft_id: UUID, draft: StoredDraft | None, account_id: int, *, delete: bool = False) -> None:
        self.draft_id = draft_id
        self.name = str(draft.snapshot.answers.get("display_name") or draft_id) if draft else str(draft_id)
        self.can_delete = draft is not None and draft.viewer(account_id).can_discard
        self.edit = draft is not None and draft.edit_source is not None
        self.confirmation = Confirmation()
        if delete and self.can_delete:
            self._ask_delete()

    @router.route("/drafts/{draft_id}/recovery")
    @classmethod
    async def open(
        cls, request: AppRequest, draft_id: UUID, mode: Literal["retry", "help", "delete"] = "retry"
    ) -> Self:
        await ensure_account(request)
        screen = await cls.load(request, draft_id, delete=mode == "delete")
        if mode == "help":
            screen.mode = "help"
        return screen

    @classmethod
    async def load(cls, request: AppRequest, draft_id: UUID, *, delete: bool = False) -> Self:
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
        return cls(draft_id, draft, draft_actor_id(actor), delete=delete)

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        name, identifier = self.name, str(self.draft_id)
        # The list and the panel both open this screen.
        from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
        from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen

        drafts = ui.routed_action(
            tr(t"draft-recovery-list = My drafts"), SavedDraftsScreen.open_drafts.custom_id(), key="drafts"
        )
        if self.mode == "done":
            return ScreenFrame(body=ui.status(tr(t"draft-recovery-deleted = Draft deleted.")), actions=(drafts,))
        if self.mode == "help":
            return ScreenFrame(
                body=ui.paragraph(
                    md_tr(t"draft-recovery-request = I need help with {name} on Discord. Draft ID: {identifier}")
                ),
                actions=(
                    ui.link(
                        tr(t"draft-recovery-community = Open community Discord"),
                        "https://discord.gg/redstone",
                        key="community",
                    ),
                    drafts,
                ),
            )
        return ScreenFrame(
            body=(
                ui.paragraph(md_tr(t"draft-recovery-failed = Could not open {name}.")),
                self.notice is not None and ui.status(self.notice, tone=ui.Tone.DANGER),
            ),
            interrupt=self.confirmation.pending,
            actions=(
                ui.routed_action(
                    tr(t"draft-recovery-retry = Try again"),
                    DraftEditorScreen.open_draft.custom_id(draft_id=self.draft_id),
                    key="retry",
                ),
                ui.action(tr(t"draft-recovery-help = Get help"), self._help, key="help"),
                self.can_delete and ui.action(tr(t"draft-recovery-delete = Delete draft"), self._confirm, key="delete"),
                drafts,
            ),
        )

    async def _help(self, event: PressEvent[RedstoneSquid]) -> None:
        self.mode = "help"

    async def _confirm(self, event: PressEvent[RedstoneSquid]) -> None:
        self._ask_delete()

    def _ask_delete(self) -> None:
        name = self.name
        self.confirmation.ask(
            tr(t"draft-recovery-delete = Delete draft"),
            (
                ui.paragraph(md_tr(t"draft-recovery-confirm = Permanently delete the answers and files in {name}?")),
                self.edit
                and ui.paragraph(tr(t"draft-recovery-published = Your published build will stay in the catalogue.")),
            ),
            confirm=tr(t"draft-recovery-delete = Delete draft"),
            note=tr(t"draft-recovery-final = This cannot be undone."),
            on_confirm=self._delete,
        )

    async def _delete(self, event: ui.ActionEvent[AppRequest]) -> None:
        await event.acknowledge()
        actor = await event.context.client.actors.resolve(event.context, refresh=True)
        self.notice = None
        try:
            await event.context.client.application_for(actor).submission_drafts.delete(self.draft_id)
        except SquidError as error:
            self.notice = error.public_text()
        except Exception:
            logging.getLogger(__name__).exception("Could not delete draft")
            self.notice = tr(t"draft-recovery-delete-failed = Could not delete this draft. Try again or get help.")
        else:
            self.mode = "done"
