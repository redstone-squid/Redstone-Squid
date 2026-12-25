"""Edit credit rows without rewriting provider identities or attribution evidence."""

from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, cast, override
from uuid import UUID

import discord

import squid_ui as ui
from squid.bot.routes import AppRequest
from squid.bot.ui import tr
from squid.core.builds.domain.credits import (
    Credit,
    CreditedName,
    CreditKind,
    CreditRole,
    NoOne,
    ProviderIdentity,
    read_creditee,
    read_credits,
)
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
    CreditKind.MINECRAFT_JAVA: tr(t"credits-kind-java = Minecraft Java"),
    CreditKind.MINECRAFT_BEDROCK: tr(t"credits-kind-bedrock = Minecraft Bedrock"),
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
    matches: tuple[tuple[Credit, str], ...] = ui.state(())
    match_revision: int = ui.state(0)

    def __init__(self, workspace: AnswerWorkspace, field_id: str) -> None:
        self.workspace = workspace
        self.field_id = field_id

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        credits = tuple(read_credits(self.workspace.answers.get(self.field_id, [])))
        revision = self.workspace.revision
        nodes: list[ScreenNode] = []
        rows: list[ScreenNode] = []
        for index, credit in enumerate(credits):
            profile_id = credit.proposed_account_id
            rows.append(
                ui.stack(
                    ui.paragraph(Text(t"{credit.name} · {_KINDS[credit.kind]} · {CREDIT_ROLES[credit.role]}")),
                    *(
                        [ui.note(tr(t"credits-proposed-account = Proposed profile: {profile_id!s}"))]
                        if credit.proposed_account_id
                        else []
                    ),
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
                                        if credit.proposed_account_id
                                        else ()
                                    ),
                                ),
                            ),
                            key=f"edit-{index}",
                            on_submit=partial(self._edit, credits, index, revision),
                        ),
                        ui.action(
                            tr(t"credits-remove = Remove credit"),
                            partial(self._remove, credits, index, revision),
                            key=f"remove-{index}",
                        ),
                        key=f"credit-{index}",
                        overflow="menu",
                    ),
                ).unbreakable()
            )
        if rows:
            # Three fit beside the rest of the section. Asking for more makes a long list search every division.
            nodes.append(ui.paginated(*rows, key="credits", title="", page_size=3))
        nodes.append(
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
                                        CreditKind.MINECRAFT_JAVA,
                                        CreditKind.MINECRAFT_BEDROCK,
                                    )
                                ),
                            ),
                            ui.forms.TextField(
                                key="name", label=tr(t"credits-player-name = Name or username"), maximum=120
                            ),
                            *(
                                (
                                    ui.forms.TextField(
                                        key="profile_query",
                                        label=tr(t"credits-nominate = Credit a public account (optional)"),
                                        placeholder=tr(t"credits-profile-query = Search by name or public account ID"),
                                        required=False,
                                        maximum=120,
                                    ),
                                )
                                if self.workspace.can_nominate_accounts
                                else ()
                            ),
                            role_field(),
                        ),
                    ),
                    key="add-name",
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
                    key="add-discord",
                    on_submit=partial(self._add_discord, credits, revision),
                ),
                ui.form_trigger(
                    tr(t"credits-add-reference = Add identity reference"),
                    _IdentityReferenceForm().spec(),
                    key="identity-reference",
                    on_submit=partial(self._add_reference, credits, revision),
                ),
                ui.action(
                    tr(t"credits-add-unknown = Creator unknown"),
                    partial(self._add_no_one, credits, revision, CreditKind.UNKNOWN),
                    key="add-unknown",
                ),
                ui.action(
                    tr(t"credits-add-common = Common design"),
                    partial(self._add_no_one, credits, revision, CreditKind.COMMON),
                    key="add-common",
                ),
                key="add-credit",
                overflow="menu",
            )
        )
        if self.matches and revision == self.match_revision:
            nodes.append(
                ui.choices(
                    *(
                        ui.choice(
                            label[:100],
                            key=str(index),
                            description=(
                                tr(t"credits-match-profile = Public profile · {account_id!s}")
                                if (account_id := match.proposed_account_id)
                                else tr(t"credits-match-name = Credited name")
                            ),
                        )
                        for index, (match, label) in enumerate(self.matches)
                    ),
                    on_change=self._pick,
                    key="credit-match",
                    placeholder=tr(t"credits-select = Select a name or public profile"),
                )
            )
        return tuple(nodes)

    async def _pick(self, event: ui.ChoiceEvent) -> None:
        credit, _ = self.matches[int(event.selected[0])]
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
            changed = replace(changed, proposed_account_id=None)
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
        profile_query = str(event.values.get("profile_query") or "").strip()
        if self.workspace.can_nominate_accounts and (kind is CreditKind.NAME or profile_query):
            service = cast(AppRequest, event.context).client.current_application().suggestions
            choices = [] if profile_query else [(credit, credit.name)]
            sources = ("creator_profiles",) if profile_query else ("creators", "creator_profiles")
            for source in sources:
                result = await service.suggest(SuggestionRequest(source, query=profile_query or name, limit=10))
                for match in result.items:
                    choice = (
                        replace(credit, proposed_account_id=UUID(match.value))
                        if source == "creator_profiles"
                        else replace(credit, who=CreditedName(match.label))
                    )
                    if (choice, match.label) not in choices:
                        choices.append((choice, match.label))
            if not choices:
                self.matches = ()
                await event.notice(tr(t"credits-no-profile = No public account matched that search."))
                return
            if profile_query or len(choices) > 1:
                self.matches = tuple(choices)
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

    async def _add_reference(self, credits: tuple[Credit, ...], revision: int, event: SubmitEvent) -> None:
        form = _IdentityReferenceForm.from_submission(event)
        username = form.kind == "discord_username"
        credit = Credit(
            who=ProviderIdentity(
                kind=CreditKind.DISCORD if username else CreditKind(form.kind),
                name=form.name,
                username=form.reference.removeprefix("@") if username else None,
                subject=None if username else form.reference.strip(),
            ),
            role=form.role,
        )
        await self._save(event.transaction, (*credits, credit), revision)


class _IdentityReferenceForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"credits-add-reference = Add identity reference")

    kind = ui.forms.ChoiceField(
        label=tr(t"credits-reference-type = Identity type"),
        options=(
            ui.forms.ChoiceOption("discord", tr(t"credits-reference-discord = Discord user ID"), "discord"),
            ui.forms.ChoiceOption(
                "discord_username", tr(t"credits-reference-discord-name = Discord username"), "discord_username"
            ),
            ui.forms.ChoiceOption(
                "minecraft_java", tr(t"credits-reference-java = Minecraft Java UUID"), "minecraft_java"
            ),
            ui.forms.ChoiceOption(
                "minecraft_bedrock", tr(t"credits-reference-bedrock = Minecraft Bedrock XUID"), "minecraft_bedrock"
            ),
        ),
    )
    reference = ui.forms.TextField(
        label=tr(t"credits-reference = Identity reference"),
        description=tr(t"credits-reference-help = Paste the ID or username for the identity type you chose."),
        maximum=100,
    )
    name = ui.forms.TextField(label=tr(t"credits-name = Display name"), maximum=120)
    role = role_field()
