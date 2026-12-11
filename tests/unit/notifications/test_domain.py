"""Notification filter and delivery rendering contracts."""

from uuid import UUID

import discord
import pytest

from squid.bot import notifications_cog as notification_module
from squid.bot.notification_text import notification_details
from squid.bot.notifications_cog import NotificationCog, render_delivery
from squid.core.builds.domain.models import BuildStatus
from squid.core.builds.models import Door
from squid.core.errors import DataIntegrityError
from squid.core.i18n import localization_for
from squid.core.notifications import PendingNotificationDelivery, RecordSubscriptionFilter, TagPredicate
from squid.core.notifications.domain import (
    NotificationKind,
    NotificationMessage,
    NotifiedBuild,
    NotifiedDraft,
    NotifiedRecord,
    SubscriptionKind,
    SubscriptionTarget,
)
from squid_i18n import discord_text, localization_scope, resolve_text
from squid_ui.content.text import Localization
from tests.support.catalogue import catalogue_name


def test_record_filter_round_trips_presence_and_exact_tag_predicates() -> None:
    record_filter = RecordSubscriptionFilter(
        build_kinds=frozenset({"door"}),
        criteria=frozenset({"fastest"}),
        tags=(TagPredicate(4), TagPredicate(7, "exact", 3.5)),
    )

    assert RecordSubscriptionFilter.from_dict(record_filter.as_dict()) == record_filter


def test_door_size_filters_round_trip_and_leave_older_filters_unchanged() -> None:
    sized = RecordSubscriptionFilter(build_kinds=frozenset({"door"}), door_sizes=frozenset({"3x3", "3x3x2"}))

    assert RecordSubscriptionFilter.from_dict(sized.as_dict()) == sized
    assert sized.as_dict()["door_sizes"] == ["3x3", "3x3x2"]
    # Follows are deduplicated by stored JSON, which has no door sizes key before they existed.
    assert "door_sizes" not in RecordSubscriptionFilter(build_kinds=frozenset({"door"})).as_dict()
    assert sized.summary({}).resolve() == "Doors · 3x3, 3x3x2"


@pytest.mark.parametrize(
    ("build_kinds", "door_size", "message"),
    [
        (frozenset(), "3by3", "unsupported door size"),
        (frozenset({"door", "extender"}), "3x3", "only be combined with doors"),
    ],
)
def test_record_filter_rejects_unusable_door_sizes(build_kinds: frozenset[str], door_size: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        RecordSubscriptionFilter(build_kinds=build_kinds, door_sizes=frozenset({door_size}))


def test_follow_equivalence_matches_stored_filters() -> None:
    def target(value: bool | int | float, *, reverse: bool = False) -> SubscriptionTarget:
        tags = (TagPredicate(1), TagPredicate(2, "exact", value))
        return SubscriptionTarget(
            SubscriptionKind.RECORD_FILTER, record_filter=RecordSubscriptionFilter(tags=tags[::-1] if reverse else tags)
        )

    SubscriptionTarget.require_unique([target(value=True), target(1)])
    with pytest.raises(ValueError, match="equivalent follow"):
        SubscriptionTarget.require_unique([target(1), target(1.0, reverse=True)])


def test_empty_record_filter_is_rejected() -> None:
    with pytest.raises(ValueError, match="at least one predicate"):
        RecordSubscriptionFilter()


def test_record_filter_rejects_values_outside_the_stable_contract() -> None:
    with pytest.raises(ValueError, match="unsupported build kind"):
        RecordSubscriptionFilter(build_kinds=frozenset({"piston"}))


def test_record_filter_rejects_ambiguous_duplicate_tag_predicates() -> None:
    with pytest.raises(ValueError, match="one predicate per tag"):
        RecordSubscriptionFilter(tags=(TagPredicate(4), TagPredicate(4, "exact", value=True)))


@pytest.mark.parametrize(
    "stored",
    [
        {"build_kinds": ["unsupported"]},
        {"tags": [{"tag_id": 1, "operator": "unsupported"}]},
        {"tags": [{"tag_id": 1}, {"tag_id": 1}]},
        {},
    ],
)
def test_corrupt_persisted_filter_is_a_data_integrity_failure(stored: dict[str, object]) -> None:
    with pytest.raises(DataIntegrityError):
        RecordSubscriptionFilter.from_dict(stored)


def test_presence_and_exact_predicates_enforce_distinct_shapes() -> None:
    with pytest.raises(ValueError, match="cannot include"):
        TagPredicate(4, "present", value=True)
    with pytest.raises(ValueError, match="require a value"):
        TagPredicate(4, "exact")


def test_delivery_renderer_uses_configured_public_site_link() -> None:
    delivery = PendingNotificationDelivery(
        id=1,
        generation=1,
        discord_id=2,
        nonce=UUID("11111111-1111-1111-1111-111111111111"),
        claim_token=UUID("22222222-2222-2222-2222-222222222222"),
        attempts=1,
        kind=NotificationKind.RECORD_GAINED,
        payload={
            "build_id": 42,
            "records": [
                {"title_id": 33, "title": "Fastest"},
                {"title_id": 44, "title": "Smallest"},
            ],
        },
    )

    assert render_delivery(delivery, "https://example.test") == (
        "Build #42 gained 2 records.\n• Fastest\n• Smallest\nhttps://example.test/builds/42\n\n"
        "View your inbox and manage updates with `/notifications`."
    )


def test_retired_record_delivery_links_to_its_release() -> None:
    delivery = PendingNotificationDelivery(
        id=1,
        generation=1,
        discord_id=2,
        nonce=UUID(int=1),
        claim_token=UUID(int=2),
        attempts=1,
        kind=NotificationKind.RECORD_RETIRED,
        payload={
            "records": [
                {
                    "title_id": 33,
                    "title": "Fastest",
                    "edition": "Bedrock",
                    "version_id": 7,
                    "title_parts": [
                        {"section": "type", "value": "Funnel", "tag_id": 1, "translations": {"zh-CN": "漏斗"}}
                    ],
                }
            ]
        },
    )

    rendered = render_delivery(delivery, "https://example.test", locale="zh-CN")
    assert "漏斗" in rendered
    assert "https://example.test/records/bedrock/33?version=7" in rendered


def test_staff_submission_delivery_uses_pending_review_command_not_public_link() -> None:
    delivery = PendingNotificationDelivery(
        id=1,
        generation=1,
        discord_id=2,
        nonce=UUID("11111111-1111-1111-1111-111111111111"),
        claim_token=UUID("22222222-2222-2222-2222-222222222222"),
        attempts=1,
        kind=NotificationKind.STAFF_BUILD_SUBMITTED,
        payload={"build_id": 42},
    )

    rendered = render_delivery(delivery, "https://example.test")

    assert rendered == (
        "Build #42 is awaiting staff review.\nOpen it in Discord with `/build browse id:42`.\n\n"
        "View your inbox and manage updates with `/notifications`."
    )


def test_delivery_renderer_localizes_at_send_time(monkeypatch: pytest.MonkeyPatch) -> None:
    delivery = PendingNotificationDelivery(
        id=1,
        generation=1,
        discord_id=2,
        nonce=UUID("11111111-1111-1111-1111-111111111111"),
        claim_token=UUID("22222222-2222-2222-2222-222222222222"),
        attempts=1,
        kind=NotificationKind.BUILD_CONFIRMED,
        payload={"build_id": 42},
    )
    monkeypatch.setattr(
        notification_module,
        "localization_for",
        lambda locale: Localization(
            locale=locale or "en",
            resources=("notifications-confirmed-summary = { $build } 已确认。",),
        ),
    )

    assert render_delivery(delivery, "https://example.test", locale="zh-CN") == (
        "Build #42 已确认。\nhttps://example.test/builds/42\n\n"
        "View your inbox and manage updates with `/notifications`."
    )


def test_notification_management_is_one_slash_workspace() -> None:
    assert NotificationCog.__cog_commands__ == []
    assert {command.name for command in NotificationCog.__cog_app_commands__} == {"notifications"}


@pytest.mark.parametrize("build_id", [None, True, 0, -1, "42"])
def test_build_messages_reject_invalid_build_ids(build_id: object) -> None:
    with pytest.raises(DataIntegrityError):
        NotificationMessage.from_payload(NotificationKind.BUILD_CONFIRMED, {"build_id": build_id})


def test_delivery_keeps_the_event_build_label() -> None:
    snapshot = {
        "id": 42,
        "catalogue_name": {
            "formal": {"first_line": "2x2 Door", "second_line": "Observerless"},
            "inline": "Observerless 2x2 Door",
        },
        "status": "pending",
        "ai_generated": True,
    }
    message = NotificationMessage.from_payload(
        NotificationKind.STAFF_BUILD_SUBMITTED, {"build_id": 42, "build_snapshot": snapshot}
    )
    assert "Pending: Observerless 2x2 Door 🤖" in notification_details(message).resolve()


def test_snapshot_keeps_its_original_size_and_renders_in_the_recipients_language() -> None:
    door = Door(door_width=3, door_height=3, orientation="Door", submission_status=BuildStatus.APPROVED)
    door.id = 42
    payload = {"build_id": door.id, **NotifiedBuild.snapshot(door)}
    door.door_width = 4
    with localization_scope(localization_for("zh-CN")):
        message = NotificationMessage.from_payload(NotificationKind.BUILD_CONFIRMED, payload)
        assert message.build is not None
        assert message.build.catalogue_name == catalogue_name("3x3门")


def test_record_messages_require_their_records() -> None:
    with pytest.raises(DataIntegrityError):
        NotificationMessage.from_payload(NotificationKind.RECORD_GAINED, {"build_id": 42})


def test_record_snapshot_requires_a_name() -> None:
    with pytest.raises(DataIntegrityError):
        NotificationMessage.from_payload(NotificationKind.RECORD_RETIRED, {"records": [{"title_id": 1}]})


def test_messages_parse_stored_payloads_and_link_to_their_subject() -> None:
    record_id = 33
    entry = {"title_id": record_id, "title": "Fastest door", "base_title": "fastest"}
    gained = NotificationMessage.from_payload(
        NotificationKind.RECORD_GAINED,
        {"build_id": 42, "records": [entry]},
        {42: NotifiedBuild(42, catalogue_name("2x2 Piston Door"))},
    )
    retired = NotificationMessage.from_payload(NotificationKind.RECORD_RETIRED, {"records": [entry, entry]})

    assert gained.build == NotifiedBuild(42, catalogue_name("2x2 Piston Door"))
    assert gained.records == (NotifiedRecord(record_id, None, "Fastest door"),)
    assert gained.href == "/builds/42"
    assert retired.build is None
    assert retired.href is None


def test_filter_summary_names_values_and_tags() -> None:
    record_filter = RecordSubscriptionFilter(
        build_kinds=frozenset({"extender", "door"}),
        criteria=frozenset({"fastest_smallest"}),
        version_scopes=frozenset({"up_to_date"}),
        tags=(TagPredicate(4), TagPredicate(7, "exact", 3)),
    )

    assert record_filter.summary({4: "Slim"}).resolve() == (
        "Doors, Extenders · Fastest smallest · Up to date · Tagged Slim · Tag #7: 3"
    )


def test_record_details_bound_large_groups_and_escape_markdown() -> None:
    record = NotifiedRecord(1, catalogue_name("**Fastest** " + "x" * 300))
    message = NotificationMessage(NotificationKind.RECORD_GAINED, NotifiedBuild(42), (record,) * 20)
    rendered = discord_text(
        resolve_text(notification_details(message), localization_for("en")),
        escape=discord.utils.escape_markdown,
    )

    assert rendered.startswith("Build #42 gained 20 records.")
    assert rendered.count("• ") == 5
    assert "…and 15 more records." in rendered
    assert "\\*\\*Fastest\\*\\*" in rendered
    assert len(rendered) < 1000


def test_draft_invitations_name_and_link_to_the_draft() -> None:
    draft_id = UUID("44444444-4444-4444-8444-444444444444")
    payload: dict[str, object] = {"draft_id": str(draft_id), "draft_title": "Compact door"}
    delivery = PendingNotificationDelivery(
        id=1,
        generation=1,
        discord_id=2,
        nonce=UUID("11111111-1111-1111-1111-111111111111"),
        claim_token=UUID("22222222-2222-2222-2222-222222222222"),
        attempts=1,
        kind=NotificationKind.DRAFT_SHARED,
        payload=payload,
    )
    untitled = NotificationMessage.from_payload(NotificationKind.DRAFT_SHARED, {"draft_id": str(draft_id)})

    assert delivery.message.draft == NotifiedDraft(draft_id, "Compact door")
    assert delivery.message.build is None
    assert render_delivery(delivery, "https://example.test") == (
        "You were invited to edit the build draft **Compact door**.\n"
        f"https://example.test/drafts/{draft_id}\n\n"
        "View your inbox and manage updates with `/notifications`."
    )
    assert render_delivery(delivery, None).splitlines()[1] == "Open it with `/build drafts`."
    assert untitled.draft == NotifiedDraft(draft_id)
    with pytest.raises(DataIntegrityError):
        NotificationMessage.from_payload(NotificationKind.DRAFT_SHARED, {"build_id": 42})
