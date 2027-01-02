"""Edit credit rows without rewriting provider identities or attribution evidence."""

from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, cast, override
from uuid import UUID

import discord

import squid_ui as ui
from squid.bot.accounts.profile_render import PLATFORM_LABELS
from squid.bot.routes import AppRequest
from squid.bot.ui import tr
from squid.core.builds.domain.credits import (
    Credit,
    CreditDetails,
    CreditedName,
    CreditKind,
    CreditRole,
    HandleText,
    NoOne,
    ProviderIdentity,
    read_creditee,
    read_credits,
)
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.platforms import Platform
from squid.core.suggestions.domain import SuggestionRequest
from squid.core.vocabulary import CREDIT_ROLES
from squid_i18n import Text
from squid_reactivity.transactions import Transaction
from squid_ui.ext.discord import PressEvent, Request, ScreenNode, SubmitEvent
from squid_ui.ext.discord.form_fields import EntityField
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.submission.ui.sections import AnswerWorkspace


_KINDS = {
    CreditKind.NAME: tr(t"credits-kind-name = Name"),
    CreditKind.DISCORD: tr(t"credits-kind-discord = Discord"),
    CreditKind.JAVA: tr(t"credits-kind-java = Minecraft Java"),
    CreditKind.BEDROCK: tr(t"credits-kind-bedrock = Minecraft Bedrock"),
    CreditKind.UNKNOWN: tr(t"credits-kind-unknown = Unknown creator"),
    CreditKind.COMMON: tr(t"credits-kind-common = Common design"),
}


def role_field(default: CreditRole = CreditRole.CREATOR) -> ui.forms.ChoiceField[CreditRole]:
    return ui.forms.ChoiceField(
        key="role",
        label=tr(t"credits-role = Contribution"),
        default=default,
        options=tuple(ui.forms.ChoiceOption(role.value, label, role) for role, label in CREDIT_ROLES.items()),
    )


def edit_credit(credit: Credit, name: str | None, role: CreditRole) -> Credit:
    """`credit` with a new role and, unless it credits no one, a new name."""
    if isinstance(credit.who, NoOne) or name is None:
        return replace(credit, role=role)
    return replace(credit, who=replace(credit.who, name=name), role=role)


class CreditEditor(ui.Component[ComponentsV2Target, Request]):
    workspace: AnswerWorkspace
    field_id: str
    matches: tuple[tuple[Credit, str, ui.TextLike], ...] = ui.state(())
    """Who the last typed name may be: the credit to add, its label, and what tells it apart."""
    match_revision: int = ui.state(0)

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        credits = tuple(read_credits(self.workspace.answers.get(self.field_id, [])))
        revision = self.workspace.revision
        return (
            # Three fit beside the rest of the section. Asking for more makes a long list search every division.
            bool(credits)
            and ui.paginated(
                *(self._credit(credits, index, revision) for index in range(len(credits))), title="", page_size=3
            ),
            ui.actions(
                ui.form_trigger(
                    tr(t"credits-add-name = Add name or Minecraft player"),
                    ui.forms.FormSpec[Request](
                        tr(t"credits-add = Add credit"),
                        (
                            ui.forms.ChoiceField(
                                key="kind",
                                label=tr(t"credits-kind = Name type"),
                                default=CreditKind.NAME,
                                options=tuple(
                                    ui.forms.ChoiceOption(kind.value, _KINDS[kind], kind)
                                    for kind in (
                                        CreditKind.NAME,
                                        CreditKind.JAVA,
                                        CreditKind.BEDROCK,
                                    )
                                ),
                            ),
                            ui.forms.TextField(
                                key="name", label=tr(t"credits-player-name = Name or username"), maximum=120
                            ),
                            role_field(),
                        ),
                    ),
                    on_submit=partial(self._add, credits, revision),
                ),
                ui.form_trigger(
                    tr(t"credits-add-discord = Choose Discord user"),
                    ui.forms.FormSpec[Request](
                        tr(t"credits-add = Add credit"),
                        (
                            EntityField(
                                key="user",
                                label=tr(t"credits-discord-user = Discord user"),
                                entity_type=ui.entity.EntityType.USER,
                            ),
                            role_field(),
                        ),
                    ),
                    on_submit=partial(self._add_discord, credits, revision),
                ),
                ui.action(
                    tr(t"credits-add-unknown = Creator unknown"),
                    partial(self._add_no_one, credits, revision, CreditKind.UNKNOWN),
                ),
                ui.action(
                    tr(t"credits-add-common = Common design"),
                    partial(self._add_no_one, credits, revision, CreditKind.COMMON),
                ),
                overflow="menu",
            ),
            bool(self.matches)
            and revision == self.match_revision
            and ui.choices(
                *(
                    ui.choice(
                        label,
                        key=index,
                        description=description,
                    )
                    for index, (_, label, description) in enumerate(self.matches)
                ),
                on_change=self._pick,
                placeholder=tr(t"credits-select = Who is this?"),
            ),
        )

    def _credit(self, credits: tuple[Credit, ...], index: int, revision: int) -> ScreenNode:
        credit = credits[index]
        return ui.stack(
            ui.paragraph(Text(t"{credit.name} · {_KINDS[credit.kind]} · {CREDIT_ROLES[credit.role]}")),
            credit.proposed_creator_id is not None and ui.note(tr(t"credits-linked = Linked to their page")),
            credit.details is not None and ui.note(Text(t"{' · '.join(row.text for row in credit.details.handles)}")),
            ui.actions(
                ui.form_trigger(
                    tr(t"credits-edit = Edit credit"),
                    ui.forms.FormSpec[Request](
                        credit.name[:45],
                        (
                            *(
                                ()
                                if isinstance(credit.who, NoOne)
                                else (
                                    ui.forms.TextField(
                                        key="name",
                                        label=tr(t"credits-name = Display name"),
                                        default=credit.name,
                                        maximum=120,
                                    ),
                                )
                            ),
                            role_field(credit.role),
                            *(
                                (
                                    ui.forms.ChoiceField(
                                        key="profile",
                                        label=tr(t"credits-profile = Profile"),
                                        default="keep",
                                        options=(
                                            ui.forms.ChoiceOption(
                                                "keep", tr(t"credits-profile-keep = Keep profile"), "keep"
                                            ),
                                            ui.forms.ChoiceOption(
                                                "clear", tr(t"credits-profile-clear = Clear profile"), "clear"
                                            ),
                                        ),
                                    ),
                                )
                                if credit.proposed_creator_id
                                else ()
                            ),
                        ),
                    ),
                    on_submit=partial(self._edit, credits, index, revision),
                ),
                not isinstance(credit.who, NoOne)
                and ui.form_trigger(
                    tr(t"credits-add-details = Add account or link"),
                    _DetailForm.for_credit(credit),
                    on_submit=partial(self._add_detail, credits, index, revision),
                ),
                credit.details is not None
                and ui.action(
                    tr(t"credits-clear-details = Clear accounts and links"),
                    partial(self._clear_details, credits, index, revision),
                ),
                ui.action(
                    tr(t"credits-remove = Remove credit"),
                    partial(self._remove, credits, index, revision),
                ),
                overflow="menu",
            ),
        ).unbreakable()

    async def _pick(self, event: ui.ChoiceEvent[Any, int]) -> None:
        credit, _, _ = self.matches[event.selected[0]]
        credits = tuple(read_credits(self.workspace.answers.get(self.field_id, [])))
        await self._save(event.transaction, (*credits, credit), self.match_revision)
        self.matches = ()

    async def _save(self, transaction: Transaction, credits: tuple[Credit, ...], revision: int) -> None:
        await self.workspace.save_values(
            transaction, {self.field_id: [credit.to_json() for credit in credits]}, base_revision=revision
        )

    async def _edit(self, credits: tuple[Credit, ...], index: int, revision: int, event: SubmitEvent) -> None:
        name = event.values.get("name")
        changed = edit_credit(
            credits[index], None if name is None else str(name), cast(CreditRole, event.values["role"])
        )
        if event.values.get("profile") == "clear":
            changed = replace(changed, proposed_creator_id=None)
        await self._save(event.transaction, (*credits[:index], changed, *credits[index + 1 :]), revision)

    async def _add_no_one(
        self, credits: tuple[Credit, ...], revision: int, kind: CreditKind, event: PressEvent
    ) -> None:
        await self._save(event.transaction, (*credits, Credit(who=NoOne(kind))), revision)

    async def _remove(self, credits: tuple[Credit, ...], index: int, revision: int, event: PressEvent) -> None:
        await self._save(event.transaction, (*credits[:index], *credits[index + 1 :]), revision)

    async def _add(self, credits: tuple[Credit, ...], revision: int, event: SubmitEvent) -> None:
        kind = cast(CreditKind, event.values["kind"])
        name = str(event.values["name"])
        credit = Credit(
            who=read_creditee(kind, name, username=name if kind is not CreditKind.NAME else None),
            role=cast(CreditRole, event.values["role"]),
        )
        if kind is CreditKind.NAME:
            service = cast(AppRequest, event.context).client.current_application().suggestions
            found = (await service.suggest(SuggestionRequest("people", query=name, limit=10))).items
            people = tuple(
                (
                    replace(credit, who=CreditedName(match.label), proposed_creator_id=UUID(match.value)),
                    match.label,
                    match.description or "",
                )
                for match in found
                if match.kind == "creator"
            )
            if people:
                self.matches = ((credit, name, tr(t"credits-match-name = Name only")), *people)
                self.match_revision = revision
                return
        await self._save(event.transaction, (*credits, credit), revision)

    async def _add_discord(self, credits: tuple[Credit, ...], revision: int, event: SubmitEvent) -> None:
        user = cast(discord.User | discord.Member, event.values["user"])
        credit = Credit(
            who=ProviderIdentity(
                kind=CreditKind.DISCORD, name=user.display_name, username=user.name, subject=str(user.id)
            ),
            role=cast(CreditRole, event.values["role"]),
        )
        await self._save(event.transaction, (*credits, credit), revision)

    async def _add_detail(self, credits: tuple[Credit, ...], index: int, revision: int, event: SubmitEvent) -> None:
        credit = credits[index]
        if credit.proposed_creator_id is not None:
            creators = cast(AppRequest, event.context).client.current_application().creators
            profile = await creators.get_public_profile(credit.proposed_creator_id)
            if profile is not None and profile.claimed:
                await event.notice(tr(t"credits-managed = They manage their own page."))
                return
        form = _DetailForm.from_submission(event)
        platform = None if form.platform == "link" else Platform(form.platform)
        Handle.parse(form.account, platform)
        known = () if credit.details is None else credit.details.handles
        details = CreditDetails((*known, HandleText(form.account.strip(), platform)), (form.source or "").strip())
        changed = replace(credit, details=details)
        await self._save(event.transaction, (*credits[:index], changed, *credits[index + 1 :]), revision)

    async def _clear_details(self, credits: tuple[Credit, ...], index: int, revision: int, event: PressEvent) -> None:
        changed = replace(credits[index], details=None)
        await self._save(event.transaction, (*credits[:index], changed, *credits[index + 1 :]), revision)


class _DetailForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"credits-add-details = Add account or link")

    platform = ui.forms.ChoiceField(
        label=tr(t"credits-detail-platform = Platform"),
        default="link",
        options=(
            ui.forms.ChoiceOption("link", tr(t"credits-detail-link = Web address"), "link"),
            *(
                ui.forms.ChoiceOption(platform.value, label, platform.value)
                for platform, label in PLATFORM_LABELS.items()
                if platform is not Platform.WEBSITE
            ),
        ),
    )
    account = ui.forms.TextField(label=tr(t"credits-detail-account = Username, ID or address"), maximum=2048)
    source = ui.forms.TextField(label=tr(t"credits-detail-source = How do you know?"), required=False, maximum=1000)

    @classmethod
    def for_credit(cls, credit: Credit) -> ui.forms.FormSpec[Request]:
        """The form, keeping what the author said before about how they know."""
        return cls(source=credit.details.source if credit.details is not None else "").spec()
