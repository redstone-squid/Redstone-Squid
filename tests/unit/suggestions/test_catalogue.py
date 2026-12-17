"""Check the source IDs, visibility, and value types published to suggestion clients."""

from unittest.mock import Mock

from squid.bootstrap.suggestions import API_SOURCES, BOT_SOURCES, FORM_SOURCES, build_registry
from squid.core.submissions.infrastructure.options import _SOURCES as FORM_OPTION_SOURCES
from squid.core.suggestions.domain import Visibility


def test_source_groups_match_their_deployment() -> None:
    # Providers defer all queries until a request, so binding needs no live services.
    forms = build_registry(Mock(), FORM_SOURCES)
    api = build_registry(Mock(), API_SOURCES)
    bot = build_registry(Mock(), BOT_SOURCES)
    form_ids = {source.id for source in forms}
    api_ids = {source.id for source in api}
    bot_ids = {source.id for source in bot}
    assert form_ids == {*FORM_OPTION_SOURCES, "approved_source_versions"}
    assert form_ids | {"notification_subscriptions", "alias_claims_pending", "starboard_settings"} <= api_ids
    guild_sources = {"starboard_names", "permission_roles", "permission_role_ids"}
    assert bot_ids == api_ids | guild_sources
    assert guild_sources.isdisjoint(api_ids)
    # Permission roles fall back to global roles outside a guild; starboards have no such fallback.
    assert bot.resolve("starboard_names").context_keys == frozenset({"guild_id"})


def test_sources_holding_unreviewed_data_are_gated() -> None:
    api = build_registry(Mock(), API_SOURCES)
    assert api.resolve("builds").visibility is Visibility.PUBLIC
    for source_id in ("accounts", "builds_pending", "tags_pending", "alias_claims_pending"):
        source = api.resolve(source_id)
        assert source.visibility is Visibility.REQUIRES_NODE
        assert source.required_nodes
