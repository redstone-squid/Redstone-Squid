"""Build mutation route tests."""

from types import SimpleNamespace
from typing import cast, override
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from litestar.testing import TestClient
from pydantic import ValidationError

from squid.api.revisions import InvalidRevisionError
from squid.api.security import Caller
from squid.api.v1.builds import change_build_category, edit_build, get_build_form
from squid.api.v1.schemas.builds import BuildChanges, BuildEditReview
from squid.core.builds.application import BuildService
from squid.core.builds.application.category_edits import BUILD_CATEGORY_EDIT, BuildCategoryChange
from squid.core.builds.application.edit_schema import DoorChanges, ExtenderChanges
from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.errors import BuildRevisionRequiredError
from squid.core.builds.form import build_edit_manifest
from squid.core.builds.models import Build, Door
from squid.core.edits.domain import RevisionConflictError
from squid.core.errors import AuthorizationError
from squid.runtime import ApiApplication
from tests.support.build_edit_runner import BuildEditRecorder
from tests.support.litestar import make_request
from tests.unit.api.fakes import TEST_CONFIG, MockPublicRecords, build_app, credential_nodes

ACCOUNT = Caller(
    kind="account",
    subject="account:1",
    nodes=credential_nodes("build.submission.create"),
    account_id=1,
)


def persisted_build(*, submitter_account_id: int = 1, status: BuildStatus = BuildStatus.PENDING) -> Build:
    return Door(
        id=42,
        submitter_account_id=submitter_account_id,
        submission_status=status,
        versions=["1.21"],
        door_width=2,
        door_height=2,
        patterns=["Regular"],
        orientation="Door",
    )


CLI = Caller(
    kind="cli",
    subject="account:1",
    nodes=credential_nodes("build.submission.create"),
    account_id=1,
)


class BuildRecorder(BuildService):
    def __init__(self, *, result: Build | None = None, edit_error: Exception | None = None) -> None:
        self.runner = BuildEditRecorder(result or persisted_build(), error=edit_error)

    @override
    async def get(self, build_id: int) -> Build:
        assert build_id == self.runner.build.id
        return self.runner.build

    def application(self) -> ApiApplication:
        """The application a request opens for `ACCOUNT`."""
        self.runner.actor = ACCOUNT.to_actor()
        return cast(ApiApplication, SimpleNamespace(builds=self, edits=self.runner, public_records=MockPublicRecords()))


async def test_build_form_revision_guards_the_next_edit() -> None:
    builds = BuildRecorder(result=persisted_build(status=BuildStatus.APPROVED))
    queries = AsyncMock()
    queries.get_public.return_value = builds.runner.build
    application = AsyncMock()
    application.submission_forms.edit_manifest.return_value = build_edit_manifest()
    form = await get_build_form.fn(make_request({"headers": []}), 42, queries, application, ACCOUNT)
    tag = form.headers["ETag"]
    assert tag == f'"build-42-r{form.content.revision}"'

    changes = BuildChanges(description="changed")
    await edit_build.fn(make_request({}), 42, changes, builds.application(), ACCOUNT, uuid4(), tag)
    with pytest.raises(RevisionConflictError):
        await edit_build.fn(make_request({}), 42, changes, builds.application(), ACCOUNT, uuid4(), tag)


@pytest.mark.asyncio
async def test_edit_hands_the_authorization_decision_to_the_service() -> None:
    """The route supplies the revision; the build service decides whether editing is allowed."""
    builds = BuildRecorder()

    response = await edit_build.fn(
        make_request({}),
        42,
        BuildChanges(description="changed"),
        builds.application(),
        ACCOUNT,
        uuid4(),
        '"build-42-r1"',
    )

    assert response.content.id == 42
    assert response.headers["ETag"] == '"build-42-r2"'
    command = builds.runner.commands[0]
    assert command.expected[0].target.key == "42"
    assert command.values.unpack() == {"description": "changed"}
    assert command.expected[0].value == 1


async def test_queued_build_edit_links_to_the_vote_and_keeps_the_current_revision() -> None:
    origin = "https://client.example"
    config = TEST_CONFIG.model_copy(update={"api": TEST_CONFIG.api.model_copy(update={"cors_origins": [origin]})})
    app, _ = build_app(config=config)
    builds = BuildRecorder()
    edits = AsyncMock()
    edits.execute.return_value.outcome.review_vote_id = 17
    application = cast(ApiApplication, SimpleNamespace(builds=builds, edits=edits, public_records=MockPublicRecords()))
    request = make_request({"litestar_app": app, "root_path": "/mounted"})

    result = await edit_build.fn(request, 42, BuildChanges(description="proposed"), application, ACCOUNT, uuid4())

    assert result.status_code == 202
    assert isinstance(result.content, BuildEditReview)
    assert result.content.id == 42
    assert result.content.review_vote_id == 17
    assert result.content.review_url == result.headers["Location"] == "/mounted/v1/vote-sessions/17"
    assert result.headers["Build-Edit-Vote"] == "17"
    assert result.headers["ETag"] == '"build-42-r1"'

    with TestClient(app) as client:
        response = client.get("/livez", headers={"Origin": origin})
    exposed = {value.strip().lower() for value in response.headers["Access-Control-Expose-Headers"].split(",")}
    assert {"etag", "build-edit-vote", "location"} <= exposed


@pytest.mark.asyncio
async def test_edit_surfaces_the_service_authorization_refusal() -> None:
    builds = BuildRecorder(edit_error=AuthorizationError())

    with pytest.raises(AuthorizationError):
        await edit_build.fn(
            make_request({}), 42, BuildChanges(), builds.application(), ACCOUNT, uuid4(), '"build-42-r1"'
        )


@pytest.mark.parametrize("tag", ['"build-42-r0"', '"build-42-r01"', '"build-42-r12345678901234567890"'])
async def test_edit_rejects_invalid_revision_tags(tag: str) -> None:
    builds = BuildRecorder()
    with pytest.raises(InvalidRevisionError):
        await edit_build.fn(42, BuildChanges(), builds.application(), ACCOUNT, uuid4(), tag)
    assert not builds.runner.commands


@pytest.mark.asyncio
async def test_edit_without_if_match_uses_latest_state() -> None:
    builds = BuildRecorder()
    await edit_build.fn(
        make_request({}), 42, BuildChanges(description="changed"), builds.application(), ACCOUNT, uuid4()
    )
    assert builds.runner.commands[0].expected[0].value is None


def test_changes_document_holds_only_supplied_fields_with_details_nested() -> None:
    changes = BuildChanges(
        version_spec="1.21+",
        patterns=["Full Lamp"],
        details=DoorChanges(door_dimensions=(2, 3, None), orientation="Trapdoor"),
    )

    assert changes.document() == {
        "version_spec": "1.21+",
        "patterns": ["Full Lamp"],
        "details": {"door_dimensions": [2, 3, None], "orientation": "Trapdoor"},
    }
    assert BuildChanges(description="notes").document() == {"description": "notes"}


def test_supplied_nulls_are_kept_as_clears() -> None:
    changes = BuildChanges(display_name=None, details=DoorChanges(visible_opening_time=None, visible_closing_time=7))
    assert changes.document() == {
        "display_name": None,
        "details": {"visible_opening_time": None, "visible_closing_time": 7},
    }
    extender = BuildChanges(details=ExtenderChanges(extension_time=4, retraction_time=None))
    assert extender.document() == {"details": {"extension_time": 4, "retraction_time": None}}


def test_lists_and_details_cannot_be_null() -> None:
    valued = BuildChanges.model_validate({"showcase_tags": [{"key": "compact"}, {"key": "speed", "value": "1.5"}]})
    assert valued.document() == {"showcase_tags": [{"key": "compact", "value": None}, {"key": "speed", "value": "1.5"}]}
    for invalid in (
        {"showcase_tags": ["compact"]},
        {"versions": None},
        {"compatibility": None},
        {"compatibility": {"editions": [{"edition": "Java"}]}, "version_spec": "Bedrock"},
        {"showcase_tags": None},
        {"patterns": None},
        {"details": None},
        {"extra_user_info": "renamed"},
    ):
        with pytest.raises(ValidationError):
            BuildChanges.model_validate(invalid)


def test_door_expansion_review_checks_the_schematic_against_the_range() -> None:
    app, _ = build_app()
    expansion = {
        "parameters": [{"name": "w", "minimum": 3, "maximum_kind": "unbounded", "repeating_steps": [1]}],
        "branches": [{"opening_width": "w", "opening_height": "4", "domain": "w is odd"}],
    }
    with TestClient(app) as client:
        response = client.post(
            "/v1/builds/door-expansion/review", json={"expansion": expansion, "opening": [2, 4, None]}
        )
        assert client.post("/v1/builds/door-expansion/review", json={"expansion": {"branches": 3}}).status_code == 422

    assert response.status_code == 200
    assert response.json() == {
        "title": "4 high",
        "sample": "outside_domain",
        "diagnostics": [{"path": "branches[0].domain", "code": "unsupported"}],
    }


async def test_a_category_change_names_the_revision_it_replaces() -> None:
    builds = BuildRecorder()
    edits = AsyncMock()
    application = cast(ApiApplication, SimpleNamespace(builds=builds, edits=edits, public_records=MockPublicRecords()))
    change = BuildCategoryChange(category=BuildCategory.EXTENDER)

    with pytest.raises(BuildRevisionRequiredError):
        await change_build_category.fn(42, change, application, ACCOUNT, uuid4())
    await change_build_category.fn(42, change, application, ACCOUNT, uuid4(), '"build-42-r1"')

    (command,) = (call.args[0] for call in edits.execute.await_args_list)
    assert (command.kind, command.expected[0].value) == (BUILD_CATEGORY_EDIT, 1)
    assert command.values.unpack() == {"category": "Extender"}
