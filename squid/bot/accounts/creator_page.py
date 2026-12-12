"""Show somebody's public creator page."""

from typing import Any, Self, override
from uuid import UUID

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.portfolio import PortfolioScreen, Specialists, build_count
from squid.bot.accounts.profile_render import public_profile_fields
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.follows import follow_control
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import card_node, tr, truncate_display_text
from squid.core.accounts.application import AccountService
from squid.core.accounts.domain import PublicCreatorProfile
from squid.core.accounts.domain.models import CreditedNameOwner
from squid.core.notifications.domain import SubscriptionKind, SubscriptionTarget
from squid.core.search.application.completion import render_value
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()

MAX_LISTED = 25
"""Maximum names offered by one Discord select."""


class CreatorPage(sd.Screen[None, Any, RedstoneSquid]):
    """A creator's public profile, rendered from the same filtered view the API serves.

    Hidden profiles omit credited names.
    """

    policy = sd.ResponseSpec(audience="personal", access=sd.Everyone(), timeout=300)

    def __init__(self, profile: PublicCreatorProfile, fallback_name: sl.TextLike) -> None:
        self.profile = profile
        self.fallback_name = fallback_name

    @classmethod
    async def load(cls, accounts: AccountService, public_id: UUID, fallback_name: sl.TextLike) -> Self:
        """Load a page, following merge redirects.

        Raises:
            ScreenUnavailable: No creator has this public ID.
        """
        profile = await accounts.get_public_profile(public_id)
        if profile is None:
            raise ScreenUnavailable(
                tr(t"bot-verify-that-creator-page-could-not-be-found = That creator page could not be found.")
            )
        return cls(profile, fallback_name)

    @router.route("/creators/{public_id}")
    @classmethod
    async def open(cls, request: AppRequest, public_id: UUID) -> Self:
        """Open a creator page privately for the requester."""
        return await cls.load(
            request.client.current_application().accounts, public_id, tr(t"creator-page-fallback-name = Creator")
        )

    @property
    def public_id(self) -> UUID:
        """The current public ID, which differs from the requested one after an account merge."""
        return self.profile.canonical_public_id or self.profile.public_id

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        profile = self.profile
        if profile.hidden:
            card = card_node(
                tr(t"bot-verify-hidden-creator-page = Hidden creator page"),
                tr(t"verify-creator-page-hidden = This creator has hidden their page."),
            )
        else:
            card = card_node(
                profile.display_name or self.fallback_name,
                profile.bio,
                fields=public_profile_fields(profile),
                media=() if profile.avatar_url is None else (profile.avatar_url,),
            )
        nodes: list[sl.LayoutNode[ComponentsV2Target, AppRequest]] = [card]
        if not profile.hidden and len(profile.aliases) > 1:
            nodes.extend(
                (
                    sl.choices(
                        *(
                            sl.choice(
                                truncate_display_text(alias.name, 95),
                                key=str(index),
                                description=build_count(alias.build_count),
                            )
                            for index, alias in enumerate(profile.aliases[:MAX_LISTED])
                        ),
                        key="credited-as",
                        placeholder=tr(t"creator-name-portfolio = Explore a credited name"),
                        on_change=self._open_name,
                    ),
                )
            )
        nodes.append(
            sl.actions(
                not profile.hidden
                and sl.routed_action(
                    tr(t"creator-portfolio = Portfolio"),
                    PortfolioScreen.open.custom_id(public_id=self.public_id),
                    key="portfolio",
                    emphasis=sl.semantic.Emphasis.STRONG,
                ),
                sl.routed_action(
                    tr(t"creator-page-builds = Builds"),
                    BuildBrowseScreen.open_creator_builds.custom_id(public_id=self.public_id),
                    key="builds",
                ),
                not profile.hidden
                and follow_control(SubscriptionTarget(SubscriptionKind.CREATOR, creator_id=self.public_id)),
                not profile.hidden
                and sl.routed_action(
                    tr(t"creator-specialists = Find specialists"), Specialists.open.custom_id(), key="specialists"
                ),
                key="creator-actions",
                overflow=sl.semantic.ControlOverflow.WRAP,
            )
        )
        return tuple(nodes)

    async def _open_name(self, event: sd.ChoiceEvent[RedstoneSquid]) -> None:
        """Search the catalogue for one name, including builds by others who share it."""
        name = self.profile.aliases[int(event.selected[0])].name
        alias = await event.context.client.current_application().accounts.get_creator_alias(name)
        if alias:
            await PortfolioScreen.credited(event.context, alias_id=alias.id)
            return
        query = f"creator:{render_value(name, quoted=True)}"
        await event.context.respond(await BuildBrowseScreen.create_search(event.context, query=query, typed=False))


class CreditedNamePage(sd.Screen[None, Any, RedstoneSquid]):
    """A shareable credit card. The same spelling can belong to several people."""

    policy = sd.ResponseSpec(audience="personal", access=sd.Everyone(), timeout=300)

    def __init__(self, alias_id: int, name: str, owners: tuple[CreditedNameOwner, ...]) -> None:
        self.alias_id = alias_id
        self.name = name
        self.owners = owners

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        credit = self.name
        nodes: list[sl.LayoutNode[ComponentsV2Target, AppRequest]] = [
            sl.heading(tr(t"portfolio-credit-title = Credited as {credit}"))
        ]
        if self.owners:
            nodes.append(
                sl.choices(
                    *(
                        sl.choice(
                            truncate_display_text(owner.name, 95),
                            key=str(owner.account_id),
                            description=build_count(owner.build_count),
                        )
                        for owner in self.owners[:MAX_LISTED]
                    ),
                    key="owners",
                    placeholder=tr(t"credit-profiles = Creators credited under this name"),
                    on_change=self._profile,
                )
            )
        nodes.append(
            sl.action_row(
                sl.routed_action(
                    tr(t"creator-portfolio = Portfolio"),
                    PortfolioScreen.credited.custom_id(alias_id=self.alias_id),
                    key="portfolio",
                    emphasis=sl.semantic.Emphasis.STRONG,
                ),
                sl.action(tr(t"creator-page-builds = Builds"), self._builds, key="builds"),
                sl.routed_action(
                    tr(t"creator-specialists = Find specialists"), Specialists.open.custom_id(), key="specialists"
                ),
            )
        )
        return tuple(nodes)

    async def _profile(self, event: sd.ChoiceEvent[RedstoneSquid]) -> None:
        await CreatorPage.open(event.context, public_id=UUID(event.selected[0]))

    async def _builds(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        query = f"creator:{render_value(self.name, quoted=True)}"
        await event.context.respond(await BuildBrowseScreen.create_search(event.context, query=query, typed=False))
