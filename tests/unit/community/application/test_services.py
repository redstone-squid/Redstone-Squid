"""Community application service tests."""

from random import Random

import pytest

from squid.core.actors import ActingContext
from squid.core.community.application import RedstonerService, WelcomeRelayService
from squid.core.community.domain import RedstonerDecisionKind, RedstonerPolicy, WelcomeRelayDecision, WelcomeRelayPolicy
from squid.core.errors import ConfigurationError


@pytest.fixture
def relay_context() -> ActingContext:
    return ActingContext.worker("welcome-relay-test")


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.mark.parametrize(
    ("forward_chance", "pending_ttl_seconds", "max_pending_members", "field"),
    [
        (2, 300, 100, "forward_chance"),
        (1, 0, 100, "pending_ttl_seconds"),
        (1, 300, 0, "max_pending_members"),
    ],
)
def test_welcome_relay_rejects_invalid_configuration(
    forward_chance: float,
    pending_ttl_seconds: float,
    max_pending_members: int,
    field: str,
) -> None:
    with pytest.raises(ConfigurationError) as exc_info:
        WelcomeRelayPolicy(
            welcome_channel_id=1,
            forward_chance=forward_chance,
            pending_ttl_seconds=pending_ttl_seconds,
            max_pending_members=max_pending_members,
        )

    assert exc_info.value.context == {"field": field}


def test_redstoner_grants_valid_post() -> None:
    service = RedstonerService(RedstonerPolicy(starboard_author_id=1, starboard_channel_id=2))

    result = service.evaluate(
        author_id=1,
        channel_id=2,
        mentioned_user_ids=[3],
        content="See https://discord.com/channels/4/5/6",
    )

    assert result.kind is RedstonerDecisionKind.GRANT
    assert result.member_id == 3
    assert result.source_message_url == "https://discord.com/channels/4/5/6"


@pytest.mark.parametrize("message_first", [False, True])
def test_welcome_relay_resolves_both_event_orders(relay_context: ActingContext, message_first: bool) -> None:
    service = WelcomeRelayService(
        WelcomeRelayPolicy(welcome_channel_id=1, forward_chance=1),
        random_source=Random(0),
    )

    # Keep the call typed while reusing it in both event orders.
    def record_message():
        return service.record_message(
            channel_id=1, is_new_member_message=True, user_id=2, system_content="Welcome Alice!"
        )

    if message_first:
        assert record_message() is None
        decision = service.record_join(2, "Alice")
    else:
        assert service.record_join(2, "Alice") is None
        decision = record_message()

    assert decision == WelcomeRelayDecision(2, "Alice", "Welcome Alice!")


@pytest.mark.parametrize("message_first", [False, True])
def test_welcome_relay_expires_either_side_of_an_unmatched_pair(
    relay_context: ActingContext, message_first: bool
) -> None:
    clock = Clock(10)
    service = WelcomeRelayService(
        WelcomeRelayPolicy(welcome_channel_id=1, forward_chance=1, pending_ttl_seconds=5),
        random_source=Random(0),
        clock=clock,
    )

    if message_first:
        assert (
            service.record_message(channel_id=1, is_new_member_message=True, user_id=2, system_content="Welcome Alice!")
            is None
        )
        clock.now = 20
        decision = service.record_join(2, "Alice")
    else:
        assert service.record_join(2, "Alice") is None
        clock.now = 20
        decision = service.record_message(
            channel_id=1, is_new_member_message=True, user_id=2, system_content="Welcome Alice!"
        )

    assert decision is None


@pytest.mark.parametrize(("enabled", "channel_id"), [(False, 1), (True, 2)])
def test_disabling_or_rerouting_welcomes_discards_pending_matches(
    relay_context: ActingContext, enabled: bool, channel_id: int
) -> None:
    service = WelcomeRelayService(WelcomeRelayPolicy(welcome_channel_id=1, forward_chance=1))
    assert (
        service.record_message(channel_id=1, is_new_member_message=True, user_id=2, system_content="Welcome Alice!")
        is None
    )
    service.configure(WelcomeRelayPolicy(welcome_channel_id=channel_id, forward_chance=1), enabled=enabled)
    assert service.record_join(2, "Alice") is None
