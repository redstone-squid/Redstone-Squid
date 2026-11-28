"""Browser-session service tests, over Discord and over a second provider alike."""

from uuid import uuid4

import httpx
import pytest
from pydantic import AnyHttpUrl, SecretStr
from whenever import Instant

from squid.config import OAuthClientCredentials, OAuthConfig, UpstreamHttpConfig
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import ActingContext, AnonymousActor, UserActor
from squid.core.auth.application.providers import DiscordOAuthProvider, OAuthProvider
from squid.core.auth.application.web import CallbackFailure, WebSessionService
from squid.core.errors import AuthenticationError, AuthorizationError, NotFoundError
from tests.support.identity_uow import WebScope
from tests.unit.auth.application.fakes import (
    HOLDER_PUBLIC_ID,
    AccountServiceRecorder,
    FakeXboxOAuthProvider,
    SessionRepository,
)

NOW = Instant.from_utc(2026, 8, 5)


def credentials() -> OAuthClientCredentials:
    return OAuthClientCredentials(
        client_id="client",
        client_secret=SecretStr("secret"),
        redirect_uri=AnyHttpUrl("https://api.example/v1/auth/discord/callback"),
    )


def discord_provider(
    transport: httpx.MockTransport | None = None,
    *,
    upstreams: UpstreamHttpConfig | None = None,
) -> DiscordOAuthProvider:
    resolved = transport or httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={"access_token": "discord-token"} if request.url.path.endswith("/oauth2/token") else {"id": "123"},
        )
    )
    return DiscordOAuthProvider(credentials(), httpx.AsyncClient(transport=resolved), upstreams=upstreams)


def service(repository: SessionRepository, *providers: OAuthProvider) -> WebSessionService:
    return WebSessionService(
        {provider.slug: provider for provider in providers},
        336,
        "session-pepper-for-tests",
        now=lambda: NOW,
        uow_factory=lambda: WebScope(repository, AccountServiceRecorder()),
    )


@pytest.mark.asyncio
async def test_oauth_state_is_durable_and_callback_issues_hashed_session() -> None:
    repository = SessionRepository()
    web = service(repository, discord_provider())

    authorize_url = await web.authorize_url("discord", "/account", context=ActingContext.direct(AnonymousActor()))
    assert repository.state is not None
    assert "code_challenge_method=S256" in authorize_url

    token, redirect_to = await web.callback(
        "discord", "code", repository.state.state, user_agent="test", context=ActingContext.direct(AnonymousActor())
    )

    assert redirect_to == "/account"
    assert repository.token_hash is not None
    assert repository.token_hash == web.hash_token(token)
    assert token.encode() not in repository.token_hash


async def test_oauth_service_uses_configured_loopback_endpoints() -> None:
    repository = SessionRepository()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = {"access_token": "discord-token"} if request.url.path.endswith("/oauth2/token") else {"id": "123"}
        return httpx.Response(200, json=payload)

    provider = discord_provider(
        httpx.MockTransport(handler),
        upstreams=UpstreamHttpConfig.model_validate(
            {
                "discord_api_url": "http://127.0.0.1:8102/discord/api",
                "discord_authorize_url": "http://127.0.0.1:8102/discord/authorize",
            }
        ),
    )
    web = service(repository, provider)

    authorize_url = await web.authorize_url("discord", None, context=ActingContext.direct(AnonymousActor()))
    assert authorize_url.startswith("http://127.0.0.1:8102/discord/authorize?")
    assert repository.state is not None
    await web.callback(
        "discord", "code", repository.state.state, user_agent=None, context=ActingContext.direct(AnonymousActor())
    )

    assert [request.url.path for request in requests] == [
        "/discord/api/oauth2/token",
        "/discord/api/users/@me",
    ]


async def test_a_second_provider_logs_in_and_lands_its_own_identity_namespace() -> None:
    """Exercise service login with a Bedrock fake and verify the namespace passed to account lookup."""
    repository = SessionRepository()
    fake = FakeXboxOAuthProvider()
    accounts = AccountServiceRecorder(account_id=7)
    web = WebSessionService(
        {fake.slug: fake},
        336,
        "session-pepper-for-tests",
        now=lambda: NOW,
        uow_factory=lambda: WebScope(repository, accounts),
    )

    authorize_url = await web.authorize_url("bedrock", "/account", context=ActingContext.direct(AnonymousActor()))
    assert authorize_url.startswith("https://xbox.example/authorize?")
    assert repository.state is not None
    assert repository.state.provider is IdentityProvider.BEDROCK
    minted_verifier = repository.state.code_verifier

    token, redirect_to = await web.callback(
        "bedrock", "code", repository.state.state, user_agent=None, context=ActingContext.direct(AnonymousActor())
    )

    assert accounts.identities == [(IdentityProvider.BEDROCK, "2535465049322445")]
    assert fake.exchanges == [("code", minted_verifier)]
    assert redirect_to == "/account"
    assert repository.account_id == 7
    assert repository.token_hash == web.hash_token(token)


async def test_a_state_minted_for_one_provider_is_not_redeemable_at_another() -> None:
    """Bind saved authorization state to its provider to prevent cross-provider callbacks."""
    repository = SessionRepository()
    web = service(repository, discord_provider(), FakeXboxOAuthProvider())

    await web.authorize_url("discord", None, context=ActingContext.direct(AnonymousActor()))
    assert repository.state is not None

    with pytest.raises(AuthenticationError):
        await web.callback(
            "bedrock", "code", repository.state.state, user_agent=None, context=ActingContext.direct(AnonymousActor())
        )


async def test_an_unknown_provider_slug_is_not_found_rather_than_unauthorized() -> None:
    """An unavailable login provider is a missing resource, not an invalid credential."""
    web = service(SessionRepository(), discord_provider())

    with pytest.raises(NotFoundError):
        await web.authorize_url("github", None, context=ActingContext.direct(AnonymousActor()))
    with pytest.raises(NotFoundError):
        await web.callback("github", "code", "state", user_agent=None, context=ActingContext.direct(AnonymousActor()))


def test_configured_clients_are_reported_per_provider() -> None:
    complete = OAuthConfig(
        discord_client_id="client",
        discord_client_secret=SecretStr("secret"),
        redirect_uri=AnyHttpUrl("https://api.example/v1/auth/discord/callback"),
    )
    assert set(complete.clients()) == {IdentityProvider.DISCORD}
    assert OAuthConfig().clients() == {}


def test_partial_credentials_are_rejected_rather_than_silently_disabling_login() -> None:
    with pytest.raises(ValueError, match="configured together"):
        OAuthConfig(discord_client_id="client")


def test_a_deployment_with_no_providers_reports_itself_unconfigured() -> None:
    web = WebSessionService(
        {}, 336, "pepper", now=lambda: NOW, uow_factory=lambda: WebScope(SessionRepository(), AccountServiceRecorder())
    )

    assert web.configured is False


async def test_linking_an_identity_another_account_holds_offers_that_account_for_merging() -> None:
    repository = SessionRepository()
    accounts = AccountServiceRecorder(account_id=42)
    web = WebSessionService(
        {"discord": discord_provider()},
        336,
        "session-pepper-for-tests",
        now=lambda: NOW,
        uow_factory=lambda: WebScope(repository, accounts),
    )
    linking = ActingContext.direct(UserActor(account_id=41, credential_id="browser:41"))
    await web.authorize_url("discord", "/settings/connections", link=True, context=linking)
    assert repository.state is not None

    with pytest.raises(CallbackFailure) as failure:
        await web.callback("discord", "code", repository.state.state, user_agent=None, context=linking)

    assert failure.value.callback_code == "identity_in_use"
    assert failure.value.merge_offer == HOLDER_PUBLIC_ID
    assert failure.value.redirect_to == "/settings/connections"
    assert accounts.offers == [(42, 41)]
    # The offer needs a fresh sign-in to complete, so the link issues no session.
    assert repository.token_hash is None


@pytest.mark.parametrize("returning_account", [None, 51, 42])
async def test_link_requires_the_account_that_started_it(returning_account: int | None) -> None:
    repository = SessionRepository()
    web = service(repository, discord_provider())
    await web.authorize_url(
        "discord",
        "/account",
        link=True,
        context=ActingContext.direct(UserActor(account_id=42, credential_id="browser:42")),
    )
    assert repository.state is not None
    attempt = web.callback(
        "discord",
        "code",
        repository.state.state,
        user_agent=None,
        context=ActingContext.direct(
            AnonymousActor()
            if returning_account is None
            else UserActor(account_id=returning_account, credential_id="browser:return")
        ),
    )
    if returning_account == 42:
        _, destination = await attempt
        assert destination == "/account"
        assert repository.account_id == 42
    else:
        with pytest.raises(AuthenticationError):
            await attempt
        assert repository.account_id is None
    assert repository.state is None


async def test_linking_requires_the_original_browser_identity() -> None:
    repository = SessionRepository()
    web = service(repository, discord_provider())
    operator = UserActor(account_id=51, credential_id="browser:session")
    target = UserActor(account_id=42, credential_id="browser:session")
    context = ActingContext(operator, target, session_id=uuid4())
    with pytest.raises(AuthorizationError):
        await web.authorize_url("discord", "/account", link=True, context=context)
    assert repository.state is None
