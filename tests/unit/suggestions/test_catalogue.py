"""Check the source IDs, visibility, and value types published to suggestion clients."""

from typing import Any, cast

from squid.core.cache import TtlCache
from squid.core.submissions.infrastructure.options import _SOURCES as FORM_OPTION_SOURCES
from squid.core.suggestions.application import SuggestionRegistry
from squid.core.suggestions.domain import Visibility
from squid.core.suggestions.infrastructure.catalogue import build_registry


def registry(*, discord: bool = False) -> SuggestionRegistry:
    """Build a registry with stub dependencies; nothing here touches the database.

    Sources are constructed eagerly but only query when asked, so the whole catalogue can be
    inspected without a database or any real service behind it.
    """
    stub = cast(Any, object())
    extras: dict[str, Any] = (
        {"starboards": stub, "permission_roles": stub, "notifications": stub, "accounts": stub} if discord else {}
    )
    return build_registry(repository=stub, cache=TtlCache(), search=stub, versions=stub, tags=stub, **extras)


def test_every_form_option_source_is_also_a_suggestion_source() -> None:
    """The two catalogues share a namespace, so a form field's options are always completable."""
    published = registry(discord=True)
    for source in (*FORM_OPTION_SOURCES, "approved_source_versions"):
        assert source in published, source


def test_guild_scoped_sources_declare_the_context_they_need() -> None:
    """The service must reject missing guild context before calling a provider."""
    discord = registry(discord=True)
    for source_id in ("starboard_names", "permission_roles"):
        assert discord.resolve(source_id).context_keys == frozenset({"guild_id"})


def test_sources_holding_unreviewed_data_are_gated() -> None:
    discord = registry(discord=True)
    for source_id in ("accounts", "builds_pending", "tags_pending", "alias_claims_pending"):
        source = discord.resolve(source_id)
        assert source.visibility is Visibility.REQUIRES_NODE
        assert source.required_nodes


def test_public_build_suggestions_cannot_leak_unconfirmed_submissions() -> None:
    """`builds` and `builds_pending` must not be interchangeable."""
    published = registry(discord=True)
    assert published.resolve("builds").visibility is Visibility.PUBLIC
    assert published.resolve("builds_pending").visibility is Visibility.REQUIRES_NODE
