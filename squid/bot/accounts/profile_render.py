"""Render identity labels and fields for private and public creator profiles.

Public rendering accepts the account service's already-filtered view. Private
rendering can include the caller's hidden identities and avatar.
"""

from collections.abc import Sequence
from urllib.parse import urlsplit

import squid_ui as ui
from squid.bot.chrome import CHROME
from squid.bot.ui import tr
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import AccountIdentity
from squid.core.creators.domain.names import CreditedNameCount
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.profiles import ProfileLink, PublicCreatorProfile, PublicHandle, avatar_url_for
from squid.core.creators.models import Creator
from squid_i18n import Text, md_tr, text_link
from squid_ui.content.text import TextLike
from squid_ui.content.text import mention as text_mention

PLATFORM_LABELS = {
    Platform.DISCORD: tr(t"bot-profile-render-discord = Discord"),
    Platform.JAVA: tr(t"bot-profile-render-minecraft-java = Minecraft (Java)"),
    Platform.BEDROCK: tr(t"bot-profile-render-minecraft-bedrock = Minecraft (Bedrock)"),
    Platform.YOUTUBE: tr(t"bot-profile-render-youtube = YouTube"),
    Platform.GITHUB: tr(t"bot-profile-render-github = GitHub"),
    Platform.WEBSITE: tr(t"bot-profile-render-website = Website"),
}


def provider_label(provider: IdentityProvider) -> Text:
    """Name a provider the way a player would."""
    return PLATFORM_LABELS[Platform(provider)]


def identity_label(identity: AccountIdentity) -> Text:
    """Name one identity for a picker or a list.

    A Discord identity renders as a mention, which is the only handle a reader can click; every
    other provider has a stored display name worth showing, and falls back to the subject.
    """
    provider = provider_label(identity.provider)
    if identity.provider is IdentityProvider.DISCORD and identity.discord_id is not None:
        subject = text_mention(identity.discord_id)
        return md_tr(t"bot-profile-render-value-2 = {provider} — {subject}")
    name = identity.display_name or identity.subject
    return md_tr(t"bot-profile-render-value = {provider} — {name}")


def handle_label(handle: PublicHandle) -> Text:
    """Name where else to find someone, as a link where the platform has web pages."""
    provider = PLATFORM_LABELS[handle.platform]
    if handle.url is not None:
        name = handle.label or (
            provider if handle.platform is not Platform.WEBSITE else urlsplit(handle.url).hostname or ""
        )
        return Text(t"{text_link(name, handle.url)}") if len(handle.url) <= 150 else Text(t"{name}")
    name = handle.value
    return md_tr(t"bot-profile-render-value = {provider} — {name}")


def own_profile_fields(profile: Creator, links: Sequence[ProfileLink]) -> list[ui.semantic.Field]:
    """Render pronouns and links; the account panel renders identity visibility separately."""
    fields = (
        profile.pronouns and ui.field(tr(t"bot-profile-render-pronouns = Pronouns"), profile.pronouns),
        bool(links)
        and ui.field(
            tr(t"bot-profile-render-links = Links"),
            Text.join("\n", (text_link(link.label, link.url) for link in links)),
            fallbacks=(Text.join("\n", (link.label for link in links)),),
        ),
    )
    return [field for field in fields if field]


def own_profile_avatar(profile: Creator, identities: tuple[AccountIdentity, ...]) -> tuple[str, ...]:
    """Return the avatar to show on the caller's own card, if one resolves.

    Unlike the public view this ignores `is_public`: you are looking at your own profile, and
    hiding the identity from strangers is not a reason to hide your own avatar from you.
    """
    source = next((identity for identity in identities if identity.id == profile.avatar_identity_id), None)
    if source is None:
        return ()
    url = avatar_url_for(source)
    return () if url is None else (url,)


def public_profile_fields(profile: PublicCreatorProfile) -> list[ui.semantic.Field]:
    """Describe what a stranger may see.

    Takes an already-filtered `PublicCreatorProfile` rather than filtering here, so the bot and
    the API cannot disagree about visibility.
    """
    full, short = credited_names(profile.aliases)
    fields = (
        profile.pronouns and ui.field(tr(t"bot-profile-render-pronouns = Pronouns"), profile.pronouns),
        bool(profile.handles)
        and ui.field(
            tr(t"bot-profile-render-elsewhere = Elsewhere"), Text.join("\n", map(handle_label, profile.handles))
        ),
        bool(profile.aliases)
        and ui.field(tr(t"bot-profile-render-creator-credit = Creator credit"), full, fallbacks=(short,)),
    )
    return [field for field in fields if field]


def credited_names(names: Sequence[CreditedNameCount]) -> tuple[Text, Text]:
    """List every name, one per line, and a list of the first ten for when they do not all fit."""
    lines = [alias_credit_label(name.name, name.build_count) for name in names]
    short: list[TextLike] = [*lines[:10]]
    if (hidden := len(lines) - 10) > 0:
        short.append(CHROME.and_n_more(hidden))
    return Text.join("\n", lines), Text.join("\n", short)


def alias_credit_label(name: str, count: int) -> Text:
    return md_tr(
        t"""
        bot-profile-render-build = {{ $count ->
            [one] {{ "*" }}*{name}** — {count} build
           *[other] {{ "*" }}*{name}** — {count} builds
        }}
        """,
    )
