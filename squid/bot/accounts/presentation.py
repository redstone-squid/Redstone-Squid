"""Messages about a linked Minecraft name."""

from squid.core.accounts.domain import IdentityRefresh
from squid_i18n import Text, md_tr


def link_message(refresh: IdentityRefresh) -> Text:
    """Confirm which Minecraft name the Discord account is now linked to."""
    name = refresh.current_name
    return md_tr(t"account-discord-linked = Your Discord account is now linked to **{name}**.")


def refresh_message(refresh: IdentityRefresh) -> Text:
    """Say whether re-reading the Minecraft name found a new one."""
    if not refresh.renamed:
        name = refresh.current_name
        return md_tr(t"account-name-unchanged = Your Minecraft name is still **{name}**. Nothing changed.")
    old = refresh.previous_name
    new = refresh.current_name
    return md_tr(t"account-name-changed = Your Minecraft name changed from **{old}** to **{new}**.")
