"""Lockstep distributions, import paths, and supported release versions."""

DISTRIBUTIONS = {
    "squid-i18n": "squid_i18n",
    "squid-reactivity": "squid_reactivity",
    "squid-replication": "squid_replication",
    "squid-storage": "squid_storage",
    "squid-ui": "squid_ui",
    "squid-ui-discord": "squid_ui/ext/discord",
    "squid-ui-slack": "squid_ui/ext/slack",
    "squid-ui-html": "squid_ui/ext/html",
    "squid-ui-widgets": "squid_ui_widgets",
}

VERSION_PATTERN = r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?"
