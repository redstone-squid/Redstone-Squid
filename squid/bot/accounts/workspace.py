"""Canonical account workflow combining identity, consent, claims, and merge operations."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from functools import partial
from typing import Any, Literal, Self, cast, override

import anyio
import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.claims import ClaimReviewComponent
from squid.bot.accounts.link_confirmation import LINK_CONFIRMATION_TIMEOUT_SECONDS, request_link_confirmation
from squid.bot.accounts.panels import (
    AccountSnapshot,
    LinkConfirmationAnswer,
    LinkConfirmationRequest,
    LinkedAccounts,
    ProfilePanel,
)
from squid.bot.accounts.presentation import link_message, refresh_message
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.lookup import pick
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.settings.personal import PersonalSettings
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.accounts.application.edits import account_target
from squid.core.accounts.domain import IdentityProvider, LinkPreview, PrivacyNoticeReceipt
from squid.core.accounts.errors import AccountNotFoundError
from squid.core.accounts.models import Account
from squid.core.actors import Actor
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_CLAIM_APPROVE,
    ACCOUNT_CLAIM_LIST,
    ACCOUNT_CLAIM_REJECT,
    ACCOUNT_IDENTITY_REFRESH,
    ACCOUNT_IDENTITY_REFRESH_ANY,
)
from squid.core.suggestions.domain import Suggestion
from squid_i18n import md_tr
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, ResponseSpec, Screen, SessionSpec, SubmitEvent
from squid_ui.ext.discord.modal import EntityField
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()


type AccountTab = Literal["profile", "accounts", "credits", "review"]


class AccountWorkspace(Screen[None, Any, RedstoneSquid]):
    """Manage the user's profile, linked accounts, and build credits."""

    policy = ResponseSpec(timeout=300, session=SessionSpec("account"))

    _account: Account | None = ui.state(None, opaque=True)
    _pending_focus: AccountTab | None = ui.state(None)
    _panels: tuple[ProfilePanel, LinkedAccounts] | None = ui.state(None, opaque=True)
    _tabs: widgets.Tabs[ComponentsV2Target, AppRequest] | None = ui.state(None, opaque=True)

    def __init__(
        self,
        *,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        actor_id: int,
        account: Account | None,
        request_link_confirmation: LinkConfirmationRequest,
        grants: Grants,
        discord_username: str | None = None,
    ) -> None:
        self._client = client
        self._edit_actor = actor
        self._actor_id = actor_id
        self._discord_username = discord_username
        self._account = account
        self._request_link_confirmation = request_link_confirmation
        self.grants = grants
        self.confirmation = Confirmation(grants)

    @classmethod
    async def create(cls, request: AppRequest) -> Self:
        """Build the workspace for the requesting user, refreshing their stored Discord avatar."""
        actor = request.user
        account = await request.client.current_application().accounts.get_account_by_identity(
            IdentityProvider.DISCORD, str(actor.id)
        )
        if account is not None:
            await refresh_discord_avatar_key(request, account, actor)

        async def open_consent(
            event: ActionEvent,
            answered: LinkConfirmationAnswer,
            *,
            preview: LinkPreview,
            on_abandon: Callable[[], Awaitable[None]] | None = None,
            timeout: float = 120.0,
        ) -> bool:
            press = event.context
            message_root = press.root
            assert message_root is not None, "a press always arrives from a mounted message"

            async def completed(prompt: ActionEvent, consent: PrivacyNoticeReceipt | None) -> None:
                await answered(prompt, consent)
                if consent is not None:
                    await message_root.schedule()

            return await request_link_confirmation(
                event,
                user_id=actor.id,
                on_answer=completed,
                preview=preview,
                on_abandon=on_abandon,
                timeout=timeout,
            )

        async def edit_actor() -> Actor:
            return await request.client.actors.resolve(request, refresh=True)

        return cls(
            client=request.client,
            actor=edit_actor,
            actor_id=actor.id,
            discord_username=actor.name,
            account=account,
            request_link_confirmation=open_consent,
            grants=await Grants.load(
                request,
                ACCOUNT_CLAIM_LIST,
                ACCOUNT_CLAIM_APPROVE,
                ACCOUNT_CLAIM_REJECT,
                ACCOUNT_IDENTITY_REFRESH,
                ACCOUNT_IDENTITY_REFRESH_ANY,
            ),
        )

    @router.route("/account", fragment="tab")
    @classmethod
    async def open_account(cls, request: AppRequest, tab: AccountTab | None = None) -> Self:
        """Open the opener's account, at `tab` when they can use it."""
        screen = await cls.create(request)
        if tab is not None:
            try:
                screen.focus(tab)
            except ValueError as error:
                raise ScreenUnavailable(tr(t"navigation-tab-unavailable = That account tab is unavailable.")) from error
        return screen

    def focus_targets(self) -> frozenset[AccountTab]:
        tabs: set[AccountTab] = {"profile", "accounts", "credits"}
        if ACCOUNT_CLAIM_LIST in self.grants:
            tabs.add("review")
        return frozenset(tabs)

    def focus(self, target: AccountTab) -> None:
        """Reveal an account tab, leaving any merge preview.

        Before loading, keep the latest request. If a reload removes the requested
        or selected tab, fall back to the first available tab. Without an account
        there are no tabs, so the request waits until one is created.
        """
        if target not in self.focus_targets():
            message = f"Unavailable account tab: {target!r}"
            raise ValueError(message)
        if self._tabs is None:
            self._pending_focus = target
        else:
            self._tabs.focus(target)
        self.confirmation.pending = None

    @override
    async def on_load(self) -> None:
        await self._rebuild()

    async def _rebuild(self, *, changed_account_id: int | None = None) -> None:
        """Reload the account and rebuild tabs from its current identity and consent state."""
        self._account = await self._client.current_application().accounts.get_account_by_identity(
            IdentityProvider.DISCORD, str(self._actor_id)
        )
        # ORM identity columns may still be None before flush.
        account_id = None if self._account is None else self._account.id
        if self._panels is not None and changed_account_id is not None:
            self._panels[0].account.edits.forget({account_target(changed_account_id).identity})
        if self._account is None or account_id is None:  # pyright: ignore[reportUnnecessaryComparison]
            self._panels = self._tabs = None
            return
        if self._panels is None or self._panels[0].account.account_id != account_id:
            snapshot = AccountSnapshot(self._client, self._edit_actor, account_id)
            linked = LinkedAccounts(
                snapshot,
                actor_id=self._actor_id,
                discord_username=self._discord_username,
                on_access_changed=self._rebuild,
            )
            self._panels = (ProfilePanel(snapshot), linked)
        profile, linked = self._panels
        await profile.account.refresh()
        tabs: list[widgets.Tab[ComponentsV2Target, AppRequest]] = [
            widgets.Tab("profile", tr(t"account-workspace-profile = Profile"), profile),
            widgets.Tab(
                "accounts", tr(t"account-workspace-accounts = Accounts"), self._identity_nodes(self._account, linked)
            ),
            widgets.Tab("credits", tr(t"account-workspace-credits = Credits"), self._claim_nodes(self._account)),
        ]
        if ACCOUNT_CLAIM_LIST in self.grants:
            accounts = self._client.application_for(await self._edit_actor()).accounts
            claims = await accounts.pending_alias_claims(with_claimants=True)
            review = ClaimReviewComponent(
                self._client, claims, actor=self._edit_actor, grants=self.grants, confirmation=self.confirmation
            )
            tabs.append(widgets.Tab("review", tr(t"account-workspace-review-claims = Review claims"), review))
        previous = self._tabs.machine_state if self._tabs is not None else None
        if self._pending_focus is not None:
            previous = widgets.TabsState(self._pending_focus)
            self._pending_focus = None
        self._tabs = widgets.Tabs(tabs, initial_state=previous, key="account-tabs")

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        welcome = self._account is None
        return ScreenFrame(
            title=tr(t"account-workspace-account = Account"),
            intro=tr(
                t"account-workspace-intro = An account gives you a creator profile "
                t"and lets you claim credit for your builds."
            )
            if welcome
            else None,
            body=self._welcome_nodes() if welcome else self._tabs,
            interrupt=self.confirmation.pending,
            actions=(
                ui.routed_action(
                    tr(t"personal-settings = Personal settings"),
                    PersonalSettings.open.custom_id(),
                    key="settings",
                ),
            ),
        )

    def _welcome_nodes(self) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        return (
            ui.section(
                ui.paragraph(
                    md_tr(
                        t"account-welcome-link = Run `/link` in Minecraft on the community server, "
                        t"then enter the code here. You can also start with just Discord."
                    )
                ),
                title=ui.heading(tr(t"account-workspace-set-up-profile = Set up your account")),
            ),
            ui.action_row(
                self._link_control(emphasis=ui.semantic.Emphasis.STRONG),
                ui.action(
                    tr(t"account-workspace-create-with-discord = Use Discord only"),
                    self._create_account,
                    key="create-account",
                ),
            ),
        )

    def _link_control(
        self, *, emphasis: ui.semantic.Emphasis = ui.semantic.Emphasis.NORMAL
    ) -> ui.semantic.FormTrigger[Request]:
        return ui.form_trigger(
            tr(t"account-workspace-link-minecraft-account = Link Minecraft account"),
            _LinkForm().spec(),
            key="link",
            on_submit=self._link,
            emphasis=emphasis,
        )

    def _identity_nodes(
        self, account: Account, linked: LinkedAccounts
    ) -> list[ui.LayoutNode[ComponentsV2Target, AppRequest]]:
        can_refresh = ACCOUNT_IDENTITY_REFRESH in self.grants and bool(account.identities_for(IdentityProvider.JAVA))
        controls: list[ui.semantic.Action[Request] | ui.semantic.FormTrigger[Request]] = [self._link_control()]
        if can_refresh:
            controls.append(
                ui.action(
                    tr(t"account-workspace-refresh-minecraft = Refresh Minecraft"),
                    self._refresh_identity,
                    key="refresh",
                )
            )
        if ACCOUNT_IDENTITY_REFRESH_ANY in self.grants:
            controls.append(
                ui.form_trigger(
                    tr(t"account-refresh-member-action = Refresh member"),
                    _RefreshMemberForm().spec(),
                    key="staff-refresh",
                    on_submit=self._refresh_member_identity,
                )
            )
        return [
            linked,
            ui.section(
                ui.paragraph(
                    md_tr(
                        t"account-link-help = Run `/link` in Minecraft on the community server, "
                        t"then enter the code here."
                    )
                ),
                can_refresh
                and ui.note(
                    tr(t"account-refresh-help = Refresh Minecraft after you change your in-game name or skin.")
                ),
                title=ui.heading(tr(t"account-link-heading = Connect Minecraft")),
            ),
            ui.actions(*controls, key="identity-tools", overflow=ui.semantic.ControlOverflow.WRAP),
            *self._merge_nodes(),
        ]

    def _claim_nodes(self, account: Account) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        return (
            ui.section(
                ui.paragraph(
                    tr(
                        t"account-claim-help = If your builds are credited to another name you used, "
                        t"submit a claim. Staff review it before adding the credit to your account."
                    )
                ),
                title=ui.heading(tr(t"account-claim-heading = Claim credit for your builds")),
            ),
            ui.actions(
                ui.action(
                    tr(t"account-search-credit-names = Search credited names"),
                    self._choose_claim,
                    key="search-claims",
                    emphasis=ui.semantic.Emphasis.STRONG,
                ),
                ui.form_trigger(
                    tr(t"account-workspace-claim-creator-credit = Enter a name manually"),
                    _ClaimForm().spec(),
                    key="claim",
                    on_submit=self._claim,
                ),
                ui.routed_action(
                    tr(t"account-credits-builds = Your builds"),
                    BuildBrowseScreen.open_creator_builds.custom_id(public_id=account.public_account_id),
                    key="builds",
                ),
                key="claim-actions",
                overflow=ui.semantic.ControlOverflow.WRAP,
            ),
        )

    def _merge_nodes(self) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        return (
            ui.section(
                ui.paragraph(
                    tr(
                        t"account-merge-help = Create a code on the account you're moving. "
                        t"Enter it on the account you want to keep to preview the transfer."
                    )
                ),
                title=ui.heading(tr(t"account-merge-heading = Merge Squid accounts")),
            ),
            ui.actions(
                ui.action(
                    tr(t"account-workspace-create-merge-code = Create merge code"),
                    self._create_merge_code,
                    key="merge-code",
                ),
                ui.form_trigger(
                    tr(t"account-merge-preview-action = Enter merge code"),
                    _MergeForm().spec(),
                    key="merge",
                    on_submit=self._request_merge,
                ),
                key="merge-code-actions",
                overflow=ui.semantic.ControlOverflow.WRAP,
            ),
        )

    async def _create_account(self, event: PressEvent) -> None:
        await self._client.current_application().accounts.get_or_create_identity(
            IdentityProvider.DISCORD, str(self._actor_id)
        )
        await self._rebuild()

    async def _link(self, event: SubmitEvent) -> None:
        """Reserve the link code while the user reviews its identity and credit effects.

        The continuation consumes the reservation on acceptance. Cancellation,
        abandonment, or a failed link releases it; `settled` prevents duplicate cleanup.
        """
        account = self._account
        form = _LinkForm.from_submission(event)
        code = form.code
        actor = await self._edit_actor()
        # Release acts as the reserving actor, even from a later prompt's interaction.
        accounts = self._client.application_for(actor).accounts
        reservation = await accounts.reserve_minecraft_link(
            code,
            ttl_seconds=int(LINK_CONFIRMATION_TIMEOUT_SECONDS),
        )
        settled = False
        settlement = asyncio.Lock()

        async def release() -> None:
            nonlocal settled
            with anyio.CancelScope(shield=True):
                async with settlement:
                    if settled:
                        return
                    await accounts.release_minecraft_link(code, reservation.token)
                    settled = True

        async def consented_account_id(consent: PrivacyNoticeReceipt) -> int:
            linked_account = account
            if linked_account is None or linked_account.id is None:  # pyright: ignore[reportUnnecessaryComparison]
                linked_account = await self._client.current_application().accounts.get_or_create_identity(
                    IdentityProvider.DISCORD,
                    str(self._actor_id),
                    consent=consent,
                )
            account_id = linked_account.id
            if account_id is None:  # pyright: ignore[reportUnnecessaryComparison]
                raise AccountNotFoundError(provider=IdentityProvider.DISCORD, subject=str(self._actor_id))
            return account_id

        async def answered(prompt: ActionEvent, consent: PrivacyNoticeReceipt | None) -> None:
            nonlocal settled
            if consent is None:
                await release()
                return
            try:
                async with settlement:
                    if settled:
                        return
                    linked_account_id = await consented_account_id(consent)
                    linker = replace((await self._edit_actor()).require_user(), account_id=linked_account_id)
                    refresh = await self._client.application_for(linker).accounts.link_minecraft_account(
                        code,
                        consent=consent,
                        reservation_token=reservation.token,
                    )
                    settled = True
            except BaseException:
                await release()
                raise
            await self._rebuild(changed_account_id=linked_account_id)
            await prompt.notice(link_message(refresh))

        try:
            opened = await self._request_link_confirmation(
                event,
                answered,
                preview=reservation.preview,
                on_abandon=release,
                timeout=LINK_CONFIRMATION_TIMEOUT_SECONDS,
            )
        except BaseException:
            # Failed or cancelled presentation never transfers the reservation to a live child.
            with anyio.CancelScope(shield=True):
                await release()
            raise
        if not opened:
            await release()

    @requires_grant(
        ACCOUNT_IDENTITY_REFRESH,
        denied=tr(t"account-refresh-forbidden = You are no longer allowed to refresh your Minecraft identity."),
    )
    async def _refresh_identity(self, event: PressEvent) -> None:
        account_id = self._account_id()
        refresh = await self._client.application_for(await self._edit_actor()).accounts.refresh_java_identity(
            account_id
        )
        await self._rebuild(changed_account_id=account_id)
        await event.notice(refresh_message(refresh))

    @requires_grant(
        ACCOUNT_IDENTITY_REFRESH_ANY,
        denied=tr(
            t"account-workspace-refresh-denied-again = You are no longer allowed to refresh another member's identity."
        ),
    )
    async def _refresh_member_identity(self, event: SubmitEvent) -> None:
        form = _RefreshMemberForm.from_submission(event)
        member = form.user
        assert isinstance(member, discord.abc.Snowflake)
        account = await self._client.current_application().accounts.get_account_by_identity(
            IdentityProvider.DISCORD, str(member.id)
        )
        if account is None or account.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            raise AccountNotFoundError(provider=IdentityProvider.DISCORD, subject=str(member.id))
        refresh = await self._client.application_for(await self._edit_actor()).accounts.refresh_java_identity(
            account.id
        )
        await self._rebuild(changed_account_id=account.id)
        await event.notice(refresh_message(refresh))

    async def _claim(self, event: SubmitEvent) -> None:
        form = _ClaimForm.from_submission(event)
        await self._submit_claim(event, form.name)

    async def _choose_claim(self, event: PressEvent) -> None:
        await pick(
            cast(PressEvent[RedstoneSquid], event),
            "creators",
            tr(t"account-search-credit-names = Search credited names"),
            self._claim_picked,
            confirm=tr(t"account-submit-claim = Submit claim"),
        )

    async def _claim_picked(self, event: ActionEvent, item: Suggestion) -> None:
        await self._submit_claim(event, item.value)

    async def _submit_claim(self, event: ActionEvent, name: str) -> None:
        claim = await self._client.application_for(await self._edit_actor()).accounts.request_alias_claim(name)
        claim_id = claim.id
        alias_name = claim.alias_name
        await event.notice(
            md_tr(
                t"account-claim-pending-review = Claim #{claim_id!s} for **{alias_name}** is awaiting staff approval.",
            )
        )

    async def _create_merge_code(self, event: PressEvent) -> None:
        code, ticket = await self._client.application_for(await self._edit_actor()).accounts.create_merge_code()
        expiry = ui.md(discord.utils.format_dt(ticket.expires_at.to_stdlib(), style="R"))
        await event.notice(
            md_tr(
                t"account-merge-code-warning = Merge code `{code}` expires {expiry}. "
                t"Keep it private. Anyone with the code can merge this account into theirs.",
            )
        )

    async def _request_merge(self, event: SubmitEvent) -> None:
        """Preview the merge and retain its code until the user confirms or cancels."""
        form = _MergeForm.from_submission(event)
        code = form.code
        preview = await self._client.application_for(await self._edit_actor()).accounts.preview_merge(code)
        aliases = len(preview.alias_names)
        identities = preview.identity_count
        builds = preview.build_count
        merge = tr(t"account-workspace-merge-accounts = Merge accounts")
        self.confirmation.ask(
            merge,
            md_tr(
                t"account-merge-transfer-preview = Move {aliases} creator "
                t"names, {identities} identities, and {builds} build credits here? This cannot be undone.",
            ),
            confirm=merge,
            on_confirm=partial(self._merge, code),
            key="merge-account",
        )

    async def _merge(self, code: str, event: ActionEvent) -> None:
        result = await self._client.application_for(await self._edit_actor()).accounts.complete_merge(code)
        await self._rebuild(changed_account_id=result.surviving_account_id)
        await event.notice(tr(t"account-merge-complete = The other account's creator page now redirects to yours."))

    def _account_id(self) -> int:
        account = self._account
        if account is None or account.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            message = "account workflow requires a persisted account"
            raise RuntimeError(message)
        return account.id


class _LinkForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"account-workspace-link-minecraft-account = Link Minecraft account")

    code = ui.forms.TextField(label=tr(t"account-workspace-in-game-link-code = In-game link code"), maximum=100)


class _RefreshMemberForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"account-workspace-refresh-member-identity = Refresh member identity")

    user = EntityField(label=tr(t"account-workspace-discord-member = Discord member"))


class _ClaimForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"account-workspace-claim-an-older-creator-name = Claim an older creator name")

    name = ui.forms.TextField(label=tr(t"account-workspace-creator-name = Creator name"), maximum=100)


class _MergeForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"account-workspace-preview-account-merge = Preview account merge")

    code = ui.forms.TextField(label=tr(t"account-workspace-merge-code = Merge code"), maximum=100)


async def refresh_discord_avatar_key(
    request: AppRequest, account: Account, user: discord.Member | discord.User
) -> None:
    """Persist the supplied Discord user's avatar hash when it differs from the stored identity.

    Opening the owner's account provides both the linked identity and a Discord
    user object; public profile rendering can then use the stored hash.
    """
    identity = account.identity_for(IdentityProvider.DISCORD, str(user.id))
    if account.id is None or identity is None or identity.id is None:  # pyright: ignore[reportUnnecessaryComparison]
        return
    key = user.avatar.key if user.avatar is not None else None
    if key != identity.avatar_key:
        await request.client.application_for(
            await request.client.actors.resolve(request)
        ).accounts.record_identity_avatar_key(identity.id, key)
