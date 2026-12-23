"""Permission groups, wording and form pieces used by several access tabs."""

from dataclasses import replace
from typing import Any

import squid_ui as ui
from squid.bot.ui import tr
from squid.core.permissions.application.administration import effect_label
from squid.core.permissions.domain.catalogue import (
    PERM_GRANT_GLOBAL,
    PERM_GRANT_GUILD,
    ROLE_DEFINITION_MANAGE,
    ROLE_DEFINITION_MANAGE_GUILD,
)
from squid_i18n import Text
from squid_ui.ext.discord import Request

DENIED = tr(t"access-change-forbidden = You are no longer allowed to change access controls.")

ALL_SERVERS = tr(t"access-in-all-servers = all servers")
"""Where bot-wide access applies, worded to follow "in"."""

RULE_GRANTS = (PERM_GRANT_GUILD, PERM_GRANT_GLOBAL)
ROLE_GRANTS = (ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE)


def effect_text(effect: int) -> Text:
    value = effect_label(effect)
    return tr(t"""
        access-rule-effect = {{ {value} ->
            [allow] Allow
            [deny] Deny
            [forbid] Always deny
           *[other] Unknown effect
        }}
        """)


def unknown_author(account_id: int | None) -> Text:
    if account_id is None:
        return tr(t"access-audit-system = System")
    return tr(t"access-audit-unknown-account = Unknown account")


def scope_guild(value: str, guild_id: int | None) -> int | None:
    return None if value == "global" else guild_id


def scope_field() -> ui.forms.ChoiceField[str]:
    return ui.forms.ChoiceField(
        key="scope",
        label=tr(t"access-view-scope = Where this applies"),
        default="guild",
        options=(
            ui.forms.ChoiceOption("guild", tr(t"access-view-this-server = This server"), "guild"),
            ui.forms.ChoiceOption("global", tr(t"access-view-everywhere = Everywhere"), "global"),
        ),
    )


def without_fields(form: ui.forms.FormSpec[Request[Any, Any]], *keys: str) -> ui.forms.FormSpec[Request[Any, Any]]:
    return replace(
        form,
        items=tuple(item for item in form.items if not isinstance(item, ui.forms.FormField) or item.key not in keys),
        prefill={key: value for key, value in form.prefill.items() if key not in keys},
    )


class AssignmentForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"access-view-change-internal-role-assignment = Change internal role assignment")

    operation = ui.forms.ChoiceField(
        label=tr(t"access-view-operation = What should change?"),
        options=(
            ui.forms.ChoiceOption("assign", tr(t"access-view-assign = Assign"), "assign"),
            ui.forms.ChoiceOption("unassign", tr(t"access-view-unassign = Unassign"), "unassign"),
        ),
    )
    reason = ui.forms.TextField(label=tr(t"access-view-reason = Reason"), required=False, maximum=500)
