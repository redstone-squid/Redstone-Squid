from collections.abc import Mapping
from dataclasses import dataclass, replace
from math import inf, nan
from typing import Any, cast, override

import discord
import pytest
from whenever import Instant

from squid.bot.voting.poll_wizard import format_duration, parse_option_lines, parse_poll_choices, parse_poll_duration
from squid.bot.voting.rendering import render_generic_poll
from squid.core.actors import UserActor
from squid.core.permissions.domain.catalogue import VOTE_LOG_DELETE_CAST, VOTE_POLL_CLOSE_ANY, VOTE_WEIGHT_STAFF
from squid.core.voting.application import RoleVoteWeightPolicy, VoteService
from squid.core.voting.domain import (
    DEFAULT_VOTE_MENU,
    BuildVoteTarget,
    DeleteLogVoteTarget,
    GenericPoll,
    PollScope,
    RoleWeight,
    VoteAlias,
    VoteChoice,
    VoteKind,
    VoteMenu,
    VoteOption,
    Voter,
    VoteRejection,
    VoteSelection,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
    validate_thresholds,
)
from squid.core.voting.errors import InvalidVoteConfigurationError
from squid.runtime import BotApplication
from squid_ui.content.text import NEUTRAL, resolve_text
from tests.support.acting import ActorBound
from tests.support.discord import FakeClient
from tests.support.services import bot_application
from tests.support.voting import GENERIC_MENU, build_snapshot, poll_snapshot

STAFF = frozenset({VOTE_WEIGHT_STAFF.name})
DELETE_LOG = frozenset({VOTE_LOG_DELETE_CAST.name})
CLOSE_ANY = frozenset({VOTE_POLL_CLOSE_ANY.name})


def poll_text(snapshot: VoteSessionSnapshot, voter_discord_ids: Mapping[Voter, int] = {}) -> str:
    payload = render_generic_poll(snapshot, voter_discord_ids)
    return "\n".join(
        child.content for child in payload.layout.walk_children() if isinstance(child, discord.ui.TextDisplay)
    )


async def test_role_policy_uses_highest_matching_multiplier_and_staff_fallback() -> None:
    async def weights(guild_id: int, kind: str) -> tuple[RoleWeight, ...]:
        assert (guild_id, kind) == (10, VoteKind.GENERIC)
        return (
            RoleWeight(10, VoteKind.GENERIC, 20, 1.5),
            RoleWeight(10, VoteKind.GENERIC, 30, 2.5),
        )

    policy = RoleVoteWeightPolicy(weights)
    snapshot = poll_snapshot()

    assert (
        await policy.calculate(
            UserActor(account_id=1, discord_user_id=100, guild_id=10, discord_role_ids=frozenset({20, 30})), snapshot
        )
        == 2.5
    )
    assert (
        await policy.calculate(UserActor(account_id=1, discord_user_id=100, guild_id=10, capabilities=STAFF), snapshot)
        == 3
    )
    assert await policy.calculate(UserActor(account_id=1, discord_user_id=100, guild_id=10), snapshot) == 1


async def test_delete_policy_rejects_a_member_without_the_delete_log_node() -> None:
    async def no_weights(guild_id: int, kind: str) -> tuple[RoleWeight, ...]:
        return ()

    policy = RoleVoteWeightPolicy(no_weights)
    snapshot = build_snapshot(kind=VoteKind.DELETE_LOG)

    assert await policy.calculate(UserActor(account_id=1, discord_user_id=100, guild_id=10), snapshot) is None
    assert (
        await policy.calculate(
            UserActor(account_id=1, discord_user_id=100, guild_id=10, capabilities=DELETE_LOG), snapshot
        )
        == 1
    )


def test_generic_tallies_keep_raw_counts_separate_from_weights() -> None:
    snapshot = poll_snapshot(
        selections=(
            VoteSelection(Voter.account(1), 10, "one", "1️⃣", 1),
            VoteSelection(Voter.account(2), 10, "one", "1️⃣", 3),
            VoteSelection(Voter.account(3), 10, "two", "2️⃣", 2),
        )
    )

    assert snapshot.raw_tallies() == {"one": 2, "two": 1}
    assert snapshot.weighted_tallies() == {"one": 4, "two": 2}


def test_hidden_poll_suppresses_live_totals_and_reports_tie_at_close() -> None:
    hidden = poll_snapshot(
        visibility=VoteVisibility.ANONYMOUS_HIDDEN,
        selections=(
            VoteSelection(Voter.account(1), 10, "one", "1️⃣", 2),
            VoteSelection(Voter.account(2), 10, "two", "2️⃣", 2),
        ),
    )
    closed = replace(hidden, status=VoteStatus.CLOSED, result=VoteSessionResult.CANCELLED)

    assert not hidden.shows_tallies
    assert closed.shows_tallies
    assert "%" not in poll_text(hidden)
    assert "Tie: One, Two" in poll_text(closed)


def test_visible_poll_lists_voters_and_keeps_their_reactions() -> None:
    visible = poll_snapshot(
        visibility=VoteVisibility.VISIBLE_LIVE,
        selections=(VoteSelection(Voter.account(42), 10, "one", "1️⃣", 1),),
    )

    assert not visible.is_anonymous
    assert "<@420>" in poll_text(visible, {Voter.account(42): 420})


def test_generic_poll_presentation_uses_host_owned_tallies() -> None:
    snapshot = poll_snapshot(
        visibility=VoteVisibility.VISIBLE_LIVE,
        selections=(VoteSelection(Voter.account(42), 10, "one", "1儭", 2),),
    )

    text = poll_text(snapshot, {Voter.account(42): 420})
    assert "One — **2 weighted** · 1 vote · 100% · <@420>" in text
    assert "??" not in text


def test_closed_poll_presentation_has_readable_outcome() -> None:
    snapshot = poll_snapshot(
        status=VoteStatus.CLOSED,
        selections=(VoteSelection(Voter.account(42), 10, "one", "1️⃣", 2),),
    )

    text = poll_text(snapshot)
    assert "Poll closed — Winner: One" in text
    assert "??" not in text


@pytest.mark.parametrize(("minutes_late", "show_scheduled"), [(14, False), (15, True)])
def test_closed_poll_shows_scheduled_time_only_after_significant_drift(minutes_late: int, show_scheduled: bool) -> None:
    snapshot = poll_snapshot(status=VoteStatus.CLOSED)
    assert snapshot.poll is not None
    poll = replace(snapshot.poll, voting_ended_at=snapshot.poll.deadline.add(minutes=minutes_late))
    text = poll_text(replace(snapshot, poll=poll))
    assert "Closed <t:" in text
    assert ("Scheduled for" in text) == show_scheduled


def test_hidden_poll_presentation_omits_every_tally_value() -> None:
    snapshot = poll_snapshot(
        visibility=VoteVisibility.ANONYMOUS_HIDDEN,
        selections=(VoteSelection(Voter.account(42), 10, "one", "1儭", 2),),
    )

    text = poll_text(snapshot)
    assert "weighted" not in text
    assert "%" not in text


@pytest.mark.parametrize(
    "visibility",
    [VoteVisibility.ANONYMOUS_LIVE, VoteVisibility.ANONYMOUS_HIDDEN],
)
def test_anonymous_polls_strip_the_voter_reaction(visibility: VoteVisibility) -> None:
    snapshot = poll_snapshot(
        visibility=visibility,
        selections=(VoteSelection(Voter.account(42), 10, "one", "1️⃣", 1),),
    )

    assert snapshot.is_anonymous
    assert "<@420>" not in poll_text(snapshot, {Voter.account(42): 420})


@pytest.mark.parametrize("kind", [VoteKind.BUILD, VoteKind.DELETE_LOG])
def test_threshold_kinds_never_carry_anonymity_metadata(kind: VoteKind) -> None:
    snapshot = build_snapshot(kind=kind)

    assert snapshot.visibility is None
    assert snapshot.is_anonymous
    assert snapshot.shows_tallies


def test_poll_creator_and_staff_may_close_but_a_bystander_may_not() -> None:
    snapshot = poll_snapshot(author_account_id=7, guild_id=10)

    assert snapshot.can_close(UserActor(account_id=7, discord_user_id=70, guild_id=10)) is None
    assert snapshot.can_close(UserActor(account_id=8, discord_user_id=80, guild_id=10, capabilities=CLOSE_ANY)) is None
    assert snapshot.can_close(UserActor(account_id=8, discord_user_id=80, guild_id=10)) is VoteRejection.NOT_AUTHORIZED
    assert snapshot.can_close(UserActor(account_id=7, discord_user_id=70, guild_id=999)) is VoteRejection.WRONG_GUILD


@pytest.mark.parametrize("kind", [VoteKind.BUILD, VoteKind.DELETE_LOG])
def test_threshold_kinds_are_not_closable_by_the_poll_command(kind: VoteKind) -> None:
    snapshot = build_snapshot(kind=kind)

    assert snapshot.can_close(UserActor(account_id=7, discord_user_id=70, guild_id=10)) is VoteRejection.NOT_AUTHORIZED


@pytest.mark.parametrize("kind", [VoteKind.BUILD, VoteKind.DELETE_LOG])
def test_threshold_kinds_require_signed_thresholds(kind: VoteKind) -> None:
    validate_thresholds(kind, 3, -3)
    with pytest.raises(InvalidVoteConfigurationError, match="require both thresholds"):
        validate_thresholds(kind, None, None)
    with pytest.raises(InvalidVoteConfigurationError, match="positive and fail thresholds negative"):
        validate_thresholds(kind, 3, 3)
    with pytest.raises(InvalidVoteConfigurationError, match="positive and fail thresholds negative"):
        validate_thresholds(kind, -3, -3)


def test_generic_polls_reject_thresholds_entirely() -> None:
    validate_thresholds(VoteKind.GENERIC, None, None)
    with pytest.raises(InvalidVoteConfigurationError, match="must not carry vote thresholds"):
        validate_thresholds(VoteKind.GENERIC, 32767, -32768)


@pytest.mark.parametrize(
    ("snapshot", "changes"),
    [
        (build_snapshot(), {"target": DeleteLogVoteTarget(1, 2, 3)}),
        (build_snapshot(kind=VoteKind.DELETE_LOG), {"target": BuildVoteTarget(42)}),
        (
            build_snapshot(),
            {
                "poll": GenericPoll(
                    "Unexpected poll",
                    VoteVisibility.ANONYMOUS_LIVE,
                    Instant.now().add(hours=1),
                )
            },
        ),
        (build_snapshot(), {"menu": GENERIC_MENU}),
        (poll_snapshot(), {"target": BuildVoteTarget(42)}),
        (poll_snapshot(), {"poll": None}),
        (poll_snapshot(), {"menu": DEFAULT_VOTE_MENU}),
    ],
    ids=(
        "build-delete-target",
        "delete-build-target",
        "threshold-poll",
        "threshold-generic-options",
        "generic-target",
        "generic-missing-poll",
        "generic-binary-options",
    ),
)
def test_vote_kind_payload_matrix_rejects_incompatible_state(
    snapshot: Any,
    changes: dict[str, object],
) -> None:
    with pytest.raises(InvalidVoteConfigurationError):
        replace(snapshot, **changes)


@pytest.mark.parametrize(
    ("visibility", "status", "anonymous", "shows_tallies"),
    [
        (VoteVisibility.ANONYMOUS_LIVE, VoteStatus.OPEN, True, True),
        (VoteVisibility.ANONYMOUS_LIVE, VoteStatus.CLOSED, True, True),
        (VoteVisibility.VISIBLE_LIVE, VoteStatus.OPEN, False, True),
        (VoteVisibility.VISIBLE_LIVE, VoteStatus.CLOSED, False, True),
        (VoteVisibility.ANONYMOUS_HIDDEN, VoteStatus.OPEN, True, False),
        (VoteVisibility.ANONYMOUS_HIDDEN, VoteStatus.CLOSED, True, True),
    ],
)
def test_poll_visibility_matrix(
    visibility: VoteVisibility,
    status: VoteStatus,
    anonymous: bool,
    shows_tallies: bool,
) -> None:
    snapshot = poll_snapshot(visibility=visibility, status=status)

    assert snapshot.is_anonymous is anonymous
    assert snapshot.shows_tallies is shows_tallies


def test_binary_aliases_may_repeat_an_option_but_not_an_emoji_per_guild() -> None:
    assert DEFAULT_VOTE_MENU.validated(VoteKind.BUILD) == DEFAULT_VOTE_MENU
    clash = VoteMenu(DEFAULT_VOTE_MENU.options, (VoteAlias("approve", "👍"), VoteAlias("deny", "👍", position=1)))
    with pytest.raises(InvalidVoteConfigurationError, match="unique"):
        clash.validated(VoteKind.BUILD)
    with pytest.raises(InvalidVoteConfigurationError, match="must select"):
        VoteMenu(DEFAULT_VOTE_MENU.options, (*DEFAULT_VOTE_MENU.aliases, VoteAlias("maybe", "🤷"))).validated(
            VoteKind.BUILD
        )


def test_a_shared_menu_keeps_only_the_first_guilds_multipliers() -> None:
    def strong(guild_id: int, multiplier: float) -> VoteMenu:
        return VoteMenu(
            (*DEFAULT_VOTE_MENU.options, VoteOption("strong_approve", VoteChoice.APPROVE, multiplier=multiplier)),
            (VoteAlias("strong_approve", "🔥", guild_id), VoteAlias("deny", "👎", guild_id, 1)),
        )

    owner_first = VoteMenu.shared([strong(1, 2.0), strong(2, 50.0)])
    elsewhere_only = VoteMenu.shared([DEFAULT_VOTE_MENU, strong(2, 50.0)])

    assert owner_first.option("strong_approve") == VoteOption("strong_approve", VoteChoice.APPROVE, multiplier=2.0)
    assert elsewhere_only.option("strong_approve") == VoteOption("strong_approve", VoteChoice.APPROVE)
    assert [alias.guild_id for alias in owner_first.aliases] == [1, 1, 2, 2]


@pytest.mark.parametrize("multiplier", [0, -1, inf, nan])
def test_role_weights_must_be_positive_and_finite(multiplier: float) -> None:
    with pytest.raises(InvalidVoteConfigurationError, match="finite"):
        RoleWeight(10, VoteKind.BUILD, 20, multiplier)


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("1m", 60), ("24h", 86400), ("30d", 2592000), ("2h15m", 8100), ("2 days 3 hours", 183600), ("1M30s", 90)],
)
def test_poll_duration_parser(value: str, seconds: int) -> None:
    assert parse_poll_duration(value) == seconds


@pytest.mark.parametrize("value", ["59s", "0m", "31d", "forever", "", "2h junk 1m", "1h!", "-1h", "1.5h", "30d1s"])
def test_poll_duration_parser_rejects_out_of_range_values(value: str) -> None:
    with pytest.raises(InvalidVoteConfigurationError):
        parse_poll_duration(value)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(3600, "1 hour"), (86400, "24 hours"), (7 * 86400, "7 days"), (1800, "30 minutes"), (2 * 86400, "2 days")],
)
def test_duration_labels_match_the_presets_where_one_exists(seconds: int, expected: str) -> None:
    assert resolve_text(format_duration(seconds), NEUTRAL).content == expected


def test_option_lines_fall_back_to_the_guild_palette_for_missing_emojis() -> None:
    menu = parse_option_lines(["Red", "🔵 | Blue"], guild_id=10, palette=("1️⃣", "2️⃣"))

    assert [(alias.emoji, option.label, option.id) for option, alias in menu.rows()] == [
        ("1️⃣", "Red", "1"),
        ("🔵", "Blue", "2"),
    ]


def test_option_lines_reject_duplicates_bad_counts_and_unusable_emojis() -> None:
    palette = ("1️⃣",)

    with pytest.raises(InvalidVoteConfigurationError, match="between 2 and 10"):
        parse_option_lines(["Only one"], guild_id=10, palette=palette)
    with pytest.raises(InvalidVoteConfigurationError, match="unique"):
        parse_option_lines(["🔵 | Blue", "🔵 | Also blue"], guild_id=10, palette=palette)
    with pytest.raises(InvalidVoteConfigurationError, match="not accessible"):
        parse_option_lines(
            ["🔵 | Blue", "🟢 | Green"],
            guild_id=10,
            palette=palette,
            emoji_is_usable=lambda emoji: emoji != "🟢",
        )
    with pytest.raises(InvalidVoteConfigurationError, match="palette does not have enough"):
        parse_option_lines(["Red", "Blue"], guild_id=10, palette=palette)


def test_a_guild_poll_may_only_be_closed_from_the_guild_that_owns_it() -> None:
    poll = poll_snapshot(author_account_id=7, guild_id=10, scope=PollScope.GUILD)

    assert poll.can_close(UserActor(account_id=7, discord_user_id=70, guild_id=10)) is None
    assert poll.can_close(UserActor(account_id=7, discord_user_id=70, guild_id=999)) is VoteRejection.WRONG_GUILD


def test_a_server_poll_is_closed_from_its_own_guild() -> None:
    poll = poll_snapshot(author_account_id=7, guild_id=10)
    close_any = frozenset({VOTE_POLL_CLOSE_ANY.name})

    assert poll.can_close(UserActor(account_id=7, discord_user_id=70, guild_id=10)) is None
    # Staff elsewhere hold a capability resolved in the wrong guild.
    assert (
        poll.can_close(UserActor(account_id=8, discord_user_id=80, guild_id=999, capabilities=close_any))
        is VoteRejection.WRONG_GUILD
    )
    assert poll.can_close(UserActor(account_id=8, discord_user_id=80, guild_id=10, capabilities=close_any)) is None
    assert poll.can_close(UserActor(account_id=8, discord_user_id=80, guild_id=10)) is VoteRejection.NOT_AUTHORIZED


async def test_publishing_a_network_poll_unscopes_its_options() -> None:
    """Guild-scoped aliases would leave every other server's card unvotable."""
    from squid.bot.voting.publisher import DiscordPollPublisher, PollPublication

    class VoteRecorder(ActorBound, VoteService):
        def __init__(self) -> None:
            self.created: dict[str, object] = {}

        @override
        async def create_generic_poll(
            self,
            *,
            question: str,
            visibility: VoteVisibility,
            duration_seconds: int,
            menu: VoteMenu,
            guild_id: int | None = None,
            scope: PollScope = PollScope.GUILD,
            now: Instant | None = None,
        ) -> int:
            actor = self.acting_actor()
            self.created = {
                "author_account_id": actor.require_account_id(),
                "question": question,
                "visibility": visibility,
                "duration_seconds": duration_seconds,
                "menu": menu,
                "guild_id": guild_id,
                "scope": scope,
                "now": now,
            }
            return 7

    @dataclass(frozen=True)
    class Guild:
        id: int

    @dataclass(frozen=True)
    class Channel:
        id: int
        guild: Guild

    class PublisherRecorder(DiscordPollPublisher):
        @override
        async def attach(self, application: BotApplication, vote_session_id: int, channel: Any) -> PollPublication:
            assert vote_session_id == 7
            return PollPublication(vote_session_id, cast(discord.Message, object()))

    votes = VoteRecorder()
    channel = Channel(id=200, guild=Guild(id=10))
    publisher = PublisherRecorder(FakeClient.serving(bot_application(votes=votes)))

    await publisher.create_and_publish(
        actor=UserActor(account_id=1, guild_id=10),
        channel=cast(Any, channel),
        question="Which?",
        visibility=VoteVisibility.ANONYMOUS_LIVE,
        duration_seconds=3600,
        menu=GENERIC_MENU,
        scope=PollScope.NETWORK,
    )

    assert votes.created["scope"] is PollScope.NETWORK
    assert votes.created["guild_id"] is None
    assert all(alias.guild_id is None for alias in cast(VoteMenu, votes.created["menu"]).aliases)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Red, Blue", ("Red", "Blue")),
        ('"Red, white", Blue', ("Red, white", "Blue")),
        ("Red, white\nBlue", ("Red, white", "Blue")),
        (r"Red\nBlue", ("Red", "Blue")),
        ("🔴 | Red, 🔵 | Blue", ("🔴 | Red", "🔵 | Blue")),
    ],
)
def test_poll_choices_accept_csv_and_lines(value: str, expected: tuple[str, ...]) -> None:
    assert parse_poll_choices(value) == expected


@pytest.mark.parametrize("value", ["Red,,Blue", "Red,", '"Red, Blue'])
def test_poll_choices_reject_empty_fields_and_unclosed_quotes(value: str) -> None:
    with pytest.raises(InvalidVoteConfigurationError):
        parse_poll_choices(value)


def test_poll_mentions_weight_only_when_it_changes_a_total() -> None:
    def ballot(account_id: int, option_id: str, weight: float) -> VoteSelection:
        return VoteSelection(Voter.account(account_id), 10, option_id, None, weight)

    even = poll_snapshot(selections=(ballot(1, "one", 1), ballot(2, "one", 1), ballot(3, "two", 1)))
    weighted = poll_snapshot(selections=(ballot(1, "one", 1), ballot(2, "two", 3)))

    assert "One — **2 votes** · 67%" in poll_text(even)
    assert "weighted" not in poll_text(even)
    assert "Two — **3 weighted** · 1 vote · 75%" in poll_text(weighted)
