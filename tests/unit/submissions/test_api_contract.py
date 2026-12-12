"""Submission HTTP payloads, dependency arguments, and provider-neutral caller identity."""

import hashlib
import json
from dataclasses import replace
from typing import override
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from pydantic import ValidationError as PydanticValidationError
from whenever import Instant

from squid.api.security import ANONYMOUS, Caller
from squid.api.v1.schemas.submissions import (
    ChoiceOptionResponse,
    DraftChangeRequest,
    DraftCreateRequest,
    FormManifestResponse,
    StoredDraftResponse,
    SubmissionAttemptResponse,
)
from squid.api.v1.submissions import (
    SubmissionDraftCommands,
    SubmissionFinalizationCommands,
    SubmissionFormReader,
    _submission_origin,
    authenticated_submission_caller,
    authenticated_submission_context,
    get_submission_drafts,
    get_submission_edits,
    get_submission_finalization,
    get_submission_forms,
    router,
)
from squid.core.actors import ActingContext, Actor, UserActor
from squid.core.builds.form import ChoiceOption, FormManifest, FormProgress, SubmissionOrigin, build_submission_manifest
from squid.core.errors import AuthenticationError
from squid.core.messages.domain.models import MessageSnapshot
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, offset_page
from squid.core.submissions.application import (
    AppliedDraftChange,
    AppliedDraftUpgrade,
    FinalizationJobSnapshot,
    FormOptionSet,
    StoredDraft,
)
from squid.core.submissions.application.drafts import draft_actor_id
from squid.core.submissions.domain import (
    DraftChange,
    DraftSnapshot,
    FinalizationJobStatus,
    FinalizedBuild,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.domain.build_edit import EditFileSelection
from tests.support.acting import ActorBound
from tests.support.draft_edits import DraftEditRecorder
from tests.support.litestar import DependencyOverrides, asgi_transport, make_request, route_app

ACCOUNT_ID = 42
JAVA_UUID = UUID("00000000-0000-4000-8000-000000000051")
INSTALLATION_ID = UUID("00000000-0000-4000-8000-000000000052")
GRANT_ID = UUID("00000000-0000-4000-8000-000000000053")
NOW = Instant.parse_iso("2026-08-11T12:00:00Z")


def stored_draft(
    *,
    owner_account_id: int = ACCOUNT_ID,
    category: str = "door",
    origin: SubmissionOrigin = SubmissionOrigin.WEB,
) -> StoredDraft:
    return StoredDraft(
        snapshot=DraftSnapshot(
            id=UUID("64760b2f-b352-45e0-9ed1-67b9da901992"),
            owner_account_id=owner_account_id,
            schema_id="build_submission.v1",
            schema_revision=2,
            category=category,
        ),
        origin=origin,
        created_at=NOW,
        updated_at=NOW,
        expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
    )


class FakeForms(SubmissionFormReader):
    def __init__(self) -> None:
        self.manifest_locales: list[str | None] = []
        self.revision_calls: list[tuple[str, int, str | None]] = []
        self.option_calls: list[tuple[str, str, str | None]] = []

    @override
    async def manifest(self, *, locale: str | None) -> FormManifest:
        self.manifest_locales.append(locale)
        return build_submission_manifest(locale)

    @override
    async def manifest_revision(self, schema_id: str, revision: int, *, locale: str | None) -> FormManifest | None:
        self.revision_calls.append((schema_id, revision, locale))
        if schema_id == "build_submission.v1" and revision == 2:
            return build_submission_manifest(locale, revision=revision)
        return None

    @override
    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        self.option_calls.append((source, category, locale))
        return FormOptionSet(source, category, 8, (ChoiceOption("slim", "Slim"),))


class FakeDrafts(ActorBound, SubmissionDraftCommands):
    def __init__(self) -> None:
        self.current = stored_draft()
        self.created_with: tuple[int, str, SubmissionOrigin, frozenset[str], str | None, UUID | None] | None = None
        self.change_seen: DraftChange | None = None
        self.deleted: tuple[UUID, int] | None = None

    @override
    async def create(
        self,
        *,
        owner_account_id: int,
        category: str,
        origin: SubmissionOrigin,
        client_capabilities: frozenset[str],
        locale: str | None,
        source_installation_id: UUID | None = None,
    ) -> StoredDraft:
        self.created_with = (
            owner_account_id,
            category,
            origin,
            client_capabilities,
            locale,
            source_installation_id,
        )
        self.current = stored_draft(
            owner_account_id=owner_account_id,
            category=category,
            origin=origin,
        )
        return self.current

    @override
    async def attention_inbox(self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20) -> Page[StoredDraft]:
        return offset_page((), offset=selector.offset, page_size=page_size)

    @override
    async def capacity(self) -> tuple[int, bool]:
        return 10, True

    @override
    async def list_active(self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20) -> Page[StoredDraft]:
        actor = self.acting_actor()
        account_id = actor.require_account_id()
        assert account_id == ACCOUNT_ID
        assert page_size == 10
        return offset_page((self.current,), offset=selector.offset, page_size=page_size)

    @override
    async def open_editor(self, draft_id: UUID) -> StoredDraft:
        return await self.get_accessible(draft_id)

    @override
    async def get_accessible(self, draft_id: UUID) -> StoredDraft:
        actor = self.acting_actor()
        assert draft_id == self.current.snapshot.id
        assert draft_actor_id(actor) == ACCOUNT_ID
        return self.current

    @override
    async def progress(self, draft: StoredDraft) -> FormProgress | None:
        return None

    async def apply_change(self, draft_id: UUID, change: DraftChange, *, locale: str | None) -> AppliedDraftChange:
        actor = self.acting_actor()
        assert draft_id == self.current.snapshot.id
        assert draft_actor_id(actor) == ACCOUNT_ID
        assert locale is None
        self.change_seen = change
        self.current = replace(self.current, snapshot=self.current.snapshot.apply(change))
        return AppliedDraftChange(self.current)

    @override
    async def upgrade_manifest(
        self, draft_id: UUID, *, expected_revision: int, target_revision: int, locale: str | None
    ) -> AppliedDraftUpgrade:
        actor = self.acting_actor()
        account_id = actor.require_account_id()
        assert draft_id == self.current.snapshot.id
        assert account_id == ACCOUNT_ID
        assert expected_revision == self.current.snapshot.revision
        assert target_revision == 2
        assert locale == "en"
        self.current = replace(
            self.current,
            snapshot=replace(
                self.current.snapshot,
                schema_revision=target_revision,
                revision=self.current.snapshot.revision + 1,
            ),
        )
        return AppliedDraftUpgrade(self.current)

    @override
    async def delete(self, draft_id: UUID) -> None:
        actor = self.acting_actor()
        account_id = actor.require_account_id()
        self.deleted = (draft_id, account_id)

    @override
    async def add_editor(self, draft_id: UUID, account_id: int) -> StoredDraft:
        raise NotImplementedError

    @override
    async def remove_editor(self, draft_id: UUID, account_id: int) -> StoredDraft:
        raise NotImplementedError


class FakeFinalization(ActorBound, SubmissionFinalizationCommands):
    @property
    @override
    def editor(self) -> None:
        return None

    def __init__(self, draft_id: UUID) -> None:
        self.snapshot = FinalizationJobSnapshot(
            job_id=UUID("3ff2c7e7-8df7-4147-853f-fea71a8c39e4"),
            draft_id=draft_id,
            draft_revision=1,
            status=FinalizationJobStatus.NEEDS_ATTENTION,
            attempts=0,
            available_at=NOW,
            attention_at=NOW,
            issues=(SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_PROCESSING),),
        )
        self.submit_calls: list[tuple[UUID, Actor, str | None, str | None]] = []
        self.status_calls: list[tuple[UUID, Actor]] = []

    @override
    async def submit(
        self, draft_id: UUID, *, locale: str | None, comment: str | None = None, files: EditFileSelection | None = None
    ) -> FinalizationJobSnapshot:
        actor = self.acting_actor()
        self.submit_calls.append((draft_id, actor, locale, comment))
        return self.snapshot

    @override
    async def status(self, draft_id: UUID) -> FinalizationJobSnapshot | None:
        actor = self.acting_actor()
        self.status_calls.append((draft_id, actor))
        return self.snapshot

    @override
    async def attempt(self, draft_id: UUID, attempt_id: UUID) -> FinalizationJobSnapshot | None:
        actor = self.acting_actor()
        assert actor.linked_account_id == ACCOUNT_ID
        return self.snapshot if draft_id == self.snapshot.draft_id and attempt_id == self.snapshot.job_id else None

    @override
    async def attempts(
        self, draft_id: UUID, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> Page[FinalizationJobSnapshot]:
        actor = self.acting_actor()
        assert actor.linked_account_id == ACCOUNT_ID
        assert draft_id == self.snapshot.draft_id
        return offset_page((self.snapshot,), offset=selector.offset, page_size=page_size)


def test_manifest_dto_is_stable_strict_and_json_safe() -> None:
    response = FormManifestResponse.from_domain(build_submission_manifest())
    payload = response.model_dump(mode="json")

    assert payload["schema_id"] == "build_submission.v1"
    assert payload["revision"] == 24
    assert any(section["id"] == "tags" for section in payload["common_sections"])
    assert payload["common_sections"][0]["fields"][0]["control"] == "text"
    assert payload["common_sections"][0]["fields"][0]["origins"] == ["cli", "discord", "fabric", "paper", "web"]
    fields = {field["id"] for section in payload["common_sections"] for field in section["fields"]}
    assert {"type_label", "include_inventories", "include_free_text", "ai_generated", "details_verified"}.isdisjoint(
        fields
    )

    with pytest.raises(PydanticValidationError):
        DraftCreateRequest.model_validate(
            {"category": "door", "origin": "web", "client_capabilities": [], "unknown": True}
        )


def test_draft_change_rejects_non_json_and_client_schematic_assertions() -> None:
    base = {
        "base_revision": 0,
        "client_instance_id": "browser:a",
        "idempotency_key": "change-key-0001",
        "operations": [
            {
                "operation_id": str(uuid4()),
                "field_id": "display_name",
                "kind": "set",
                "value": "Compact door",
            }
        ],
    }

    with pytest.raises(PydanticValidationError):
        DraftChangeRequest.model_validate({**base, "has_ready_schematic": True})

    for invalid_key in (123, {}, [], None, "short"):
        with pytest.raises(PydanticValidationError):
            DraftChangeRequest.model_validate({**base, "idempotency_key": invalid_key})

    with pytest.raises(PydanticValidationError):
        DraftChangeRequest.model_validate(
            {
                "base_revision": 0,
                "client_instance_id": "browser:a",
                "idempotency_key": "change-key-0001",
                "operations": [
                    {
                        "operation_id": str(uuid4()),
                        "field_id": "display_name",
                        "kind": "set",
                        "value": uuid4(),
                    }
                ],
            }
        )


def test_draft_change_key_publishes_its_complete_wire_constraints() -> None:
    key_schema = DraftChangeRequest.model_json_schema()["properties"]["idempotency_key"]

    assert key_schema == {
        "maxLength": 255,
        "minLength": 8,
        "pattern": r"^[\x21-\x7e]{8,255}$",
        "title": "Idempotency Key",
        "type": "string",
    }


@pytest.mark.parametrize(
    ("revision", "expected_digest"),
    [
        (2, "2c236412ca422f89e222b2e3d93e90d7e1147e2ed6d580e6488f3a658c2c0aa6"),
        (3, "3e7da454f1c9051b065bbdca821672843069169ec14ac6f7a65a72a12c04213a"),
        (4, "347029c10c1d041e79ef8e80f1ea6635fd1e4fbe4f9e445905f8d04f37569b60"),
    ],
)
def test_checked_in_manifest_wire_contract_is_immutable(revision: int, expected_digest: str) -> None:
    """Pin the full wire shape of each published manifest revision.

    Field IDs, value kinds, options, visibility, and validation rules must not change within a
    revision; that needs a new revision. Rewording English labels or help text, or adding presentation
    hints such as units, is allowed like a translation update, but update the digest deliberately.
    """
    payload = FormManifestResponse.from_domain(build_submission_manifest("en", revision=revision)).model_dump(
        mode="json"
    )
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()

    assert hashlib.sha256(canonical).hexdigest() == expected_digest


async def test_submission_routes_map_forms_and_owned_draft_operations() -> None:
    overrides: DependencyOverrides = {}
    forms = FakeForms()
    drafts = FakeDrafts()
    finalization = FakeFinalization(drafts.current.snapshot.id)

    async def form_dependency() -> FakeForms:
        return forms

    async def draft_dependency() -> FakeDrafts:
        return drafts

    async def finalization_dependency() -> FakeFinalization:
        return finalization

    async def account_dependency() -> ActingContext:
        return ActingContext.direct(UserActor(account_id=ACCOUNT_ID))

    caller = Caller(kind="account", subject=f"account:{ACCOUNT_ID}", account_id=ACCOUNT_ID)

    async def caller_dependency() -> Caller:
        return caller

    overrides[get_submission_edits] = lambda: DraftEditRecorder(drafts)
    overrides[get_submission_forms] = form_dependency
    overrides[get_submission_drafts] = draft_dependency
    overrides[get_submission_finalization] = finalization_dependency
    overrides[authenticated_submission_context] = account_dependency
    overrides[authenticated_submission_caller] = caller_dependency
    app = route_app(
        [router],
        overrides=overrides,
        handle_errors=True,
        caller=caller,
    )
    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        manifest_response = await client.get("/submissions/form/current", headers={"Accept-Language": "zh-TW"})
        pinned_manifest_response = await client.get(
            "/submissions/form/schemas/build_submission.v1/revisions/2", headers={"Accept-Language": "zh-TW"}
        )
        missing_revision = await client.get("/submissions/form/schemas/build_submission.v1/revisions/999")
        assert missing_revision.status_code == 404
        options_response = await client.get(
            "/submissions/form/options/approved_restrictions", params={"category": "door"}
        )
        create_response = await client.post(
            "/submissions/drafts",
            json={"category": "door", "origin": "web", "client_capabilities": ["repeatable_text"]},
        )
        draft_id = create_response.json()["id"]
        change = {
            "base_revision": 0,
            "client_instance_id": "paper:player-session",
            "idempotency_key": "change-key-0001",
            "operations": [
                {"operation_id": str(uuid4()), "field_id": "display_name", "kind": "set", "value": "Compact door"}
            ],
        }
        headers = {"If-Match": create_response.headers["ETag"]}
        change_path = f"/submissions/drafts/{draft_id}/changes"
        change_response = await client.post(change_path, headers=headers, json=change)
        stale = await client.post(change_path, headers=headers, json=change | {"idempotency_key": "change-key-0002"})
        assert stale.status_code == 412
        upgrade_response = await client.post(
            f"/submissions/drafts/{draft_id}/manifest-upgrade", json={"base_revision": 1, "target_revision": 2}
        )
        list_response = await client.get("/submissions/drafts")
        get_response = await client.get(f"/submissions/drafts/{draft_id}")
        submit_response = await client.post(f"/submissions/drafts/{draft_id}/attempts")
        commented = await client.post(f"/submissions/drafts/{draft_id}/attempts", json={"comment": "Measured again"})
        assert commented.status_code == 202
        submission_response = await client.get(f"/submissions/drafts/{draft_id}/status")
        conditional = await client.get(
            f"/submissions/drafts/{draft_id}/status",
            headers={"If-None-Match": "W/" + submission_response.headers["etag"]},
        )
        assert conditional.status_code == 304
        assert conditional.content == b""
        previous = finalization.snapshot
        finalization.snapshot = replace(previous, status=FinalizationJobStatus.CLAIMED)
        changed = await client.get(
            f"/submissions/drafts/{draft_id}/status", headers={"If-None-Match": conditional.headers["etag"]}
        )
        assert changed.status_code == 200
        assert changed.json()["draft_revision"] == submission_response.json()["draft_revision"]
        assert changed.headers["etag"] != conditional.headers["etag"]
        finalization.snapshot = previous
        assert conditional.headers["etag"] == submission_response.headers["etag"]
        history_response = await client.get(f"/submissions/drafts/{draft_id}/attempts")
        detail_response = await client.get(f"/submissions/drafts/{draft_id}/attempts/{finalization.snapshot.job_id}")
        empty_history = await client.get(f"/submissions/drafts/{draft_id}/attempts?offset=1")
        invalid_limit = await client.get(f"/submissions/drafts/{draft_id}/attempts?page_size=51")
        delete_response = await client.delete(f"/submissions/drafts/{draft_id}")
    assert manifest_response.status_code == 200
    assert manifest_response.json()["schema_id"] == "build_submission.v1"
    assert forms.manifest_locales == ["zh-CN"]
    assert pinned_manifest_response.status_code == 200
    assert pinned_manifest_response.json()["revision"] == 2
    assert forms.revision_calls == [("build_submission.v1", 2, "zh-CN"), ("build_submission.v1", 999, "en")]
    assert options_response.status_code == 200
    assert options_response.json()["options"] == [{"value": "slim", "label": "Slim", "value_type": None}]
    assert forms.option_calls == [("approved_restrictions", "door", "en")]
    assert create_response.status_code == 201
    assert create_response.json()["origin"] == "web"
    assert drafts.created_with == (ACCOUNT_ID, "door", SubmissionOrigin.WEB, frozenset({"repeatable_text"}), "en", None)
    assert change_response.status_code == 200
    assert change_response.json()["draft"]["revision"] == 1
    assert change_response.json()["replayed"] is False
    assert change_response.headers["ETag"] == f'"draft-{draft_id}-r1"'
    assert get_response.headers["ETag"] == f'"draft-{draft_id}-r2"'
    assert drafts.change_seen is not None
    assert drafts.change_seen.operations[0].value == "Compact door"
    assert list_response.status_code == 200
    assert upgrade_response.headers["ETag"] == get_response.headers["ETag"]
    assert upgrade_response.status_code == 200
    assert upgrade_response.json()["draft"]["schema_revision"] == 2
    assert list_response.json() == {
        "limit": 10,
        "can_create": True,
        "drafts": [
            {
                "id": draft_id,
                "role": "owner",
                "inferred": False,
                "schema_id": "build_submission.v1",
                "schema_revision": 2,
                "category": "door",
                "revision": 2,
                "status": "editing",
                "origin": "web",
                "display_name": "Compact door",
                "source_build_id": None,
                "issue_count": 0,
                "progress": None,
                "created_at": "2026-08-11T12:00:00Z",
                "updated_at": "2026-08-11T12:00:00Z",
                "expires_at": "2026-08-18T12:00:00Z",
            }
        ],
    }
    assert get_response.json()["answers"] == {"display_name": "Compact door"}
    assert submit_response.status_code == 202
    assert submit_response.json() == {
        "submission_id": None,
        "draft_id": draft_id,
        "attempt_id": str(finalization.snapshot.job_id),
        "attempt_number": 1,
        "input_sha256": None,
        "draft_revision": 1,
        "status": "needs_attention",
        "issues": [{"field_id": "schematic", "reason": "schematic_processing"}],
        "build_id": None,
    }
    assert submission_response.json() == submit_response.json()
    assert history_response.json()["items"] == [submit_response.json()]
    assert detail_response.json() == submit_response.json()
    assert empty_history.json()["items"] == []
    assert invalid_limit.status_code == 422
    assert finalization.submit_calls == [
        (UUID(draft_id), caller.to_actor(), "en", note) for note in (None, "Measured again")
    ]
    assert finalization.status_calls == [(UUID(draft_id), caller.to_actor())] * 3
    assert delete_response.status_code == 204
    assert drafts.deleted == (UUID(draft_id), ACCOUNT_ID)


async def test_draft_authentication_requires_a_human_account() -> None:
    with pytest.raises(AuthenticationError):
        await authenticated_submission_context(ANONYMOUS)


async def test_draft_authentication_accepts_the_signed_in_account() -> None:
    caller = Caller(
        kind="account",
        subject="account:42",
        account_id=42,
    )

    assert (await authenticated_submission_context(caller)).effective.require_account_id() == 42


async def test_player_grant_derives_minecraft_origin() -> None:
    caller = Caller(
        kind="minecraft_player",
        subject="minecraft-grant:test",
        account_id=42,
        minecraft_origin="paper",
        java_uuid=JAVA_UUID,
        installation_id=INSTALLATION_ID,
        grant_id=GRANT_ID,
    )

    actor = await authenticated_submission_caller(make_request({"type": "http", "user": caller}))

    assert actor is caller
    assert _submission_origin(actor) is SubmissionOrigin.PAPER


async def test_cli_session_derives_distinct_submission_origin() -> None:
    device_id = UUID("ea252a1c-0bcd-47f7-84d8-36e6801eb374")
    session_id = UUID("f5f51999-37c1-4a85-9d7e-f53875428f99")
    caller = Caller(
        kind="cli",
        subject=f"cli-session:{session_id}",
        account_id=42,
        cli_device_id=device_id,
        cli_session_id=session_id,
    )

    actor = await authenticated_submission_caller(make_request({"type": "http", "user": caller}))

    assert actor is caller
    assert _submission_origin(actor) is SubmissionOrigin.CLI


def test_inferred_draft_quotes_its_discord_post_and_marks_unresolved_fields() -> None:
    draft = replace(
        stored_draft(origin=SubmissionOrigin.DISCORD),
        inferred=True,
        source_messages=(
            MessageSnapshot(id=3, channel_id=2, guild_id=1, content="3x3 piston door", created_at=NOW),
            MessageSnapshot(id=4, channel_id=2),
        ),
        source_issues=("door_width",),
    )

    response = StoredDraftResponse.from_domain(draft, None, ACCOUNT_ID)

    assert response.inferred
    first, direct = response.source_messages
    assert (first.content, first.url) == ("3x3 piston door", "https://discord.com/channels/1/2/3")
    assert first.created_at == NOW.to_stdlib()
    assert direct.url is None
    assert response.unresolved_fields == ["door_width"]


def test_finalization_response_does_not_expose_worker_or_target_internals() -> None:
    snapshot = FinalizationJobSnapshot(
        job_id=UUID("3ff2c7e7-8df7-4147-853f-fea71a8c39e4"),
        draft_id=stored_draft().snapshot.id,
        draft_revision=2,
        status=FinalizationJobStatus.COMPLETED,
        attempts=2,
        available_at=NOW,
        claimed_at=None,
        claim_token=None,
        completed_at=NOW,
        last_error="private worker detail",
        result=FinalizedBuild(91),
        input_sha256="a" * 64,
    )

    payload = SubmissionAttemptResponse.from_domain(snapshot).model_dump(mode="json")

    assert payload["build_id"] == 91
    assert payload["input_sha256"] == "a" * 64
    assert "job_id" not in payload
    assert "attempts" not in payload
    assert "last_error" not in payload
    assert "target_key" not in payload
    assert "origin" not in payload


@pytest.mark.parametrize(
    "caller",
    [
        Caller(kind="cli", subject="cli-session:missing", account_id=42),
        Caller(kind="minecraft_player", subject="minecraft-grant:missing", account_id=42, minecraft_origin="fabric"),
        Caller(
            kind="minecraft_player",
            subject="minecraft-grant:paper",
            account_id=42,
            minecraft_origin="paper",
            java_uuid=JAVA_UUID,
            grant_id=GRANT_ID,
        ),
        Caller(
            kind="minecraft_player",
            subject="minecraft-grant:fabric",
            account_id=42,
            minecraft_origin="fabric",
            java_uuid=JAVA_UUID,
            grant_id=GRANT_ID,
            installation_id=INSTALLATION_ID,
        ),
    ],
)
async def test_submission_caller_rejects_incomplete_or_inconsistent_origin(caller: Caller) -> None:
    with pytest.raises(AuthenticationError):
        await authenticated_submission_caller(make_request({"type": "http", "user": caller}))


def test_choice_option_response_accepts_version_names() -> None:
    response = ChoiceOptionResponse.from_domain(ChoiceOption("Java 26.3.0", "Java 26.3.0"))

    assert response.value == "Java 26.3.0"
