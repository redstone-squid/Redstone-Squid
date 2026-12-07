"""Account ownership and catalogue export contracts against the migrated schema."""

import csv
import json
from functools import partial
from io import StringIO
from unittest.mock import Mock
from zipfile import ZipFile

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.infrastructure.export import AccountExports
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application.queries import BuildListSort
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.builds.models import Build, OtherBuild
from squid.core.catalogue_exports import CatalogueExports
from squid.core.exports import ExportFormat
from squid.core.notifications.domain import SubscriptionKind
from squid.core.notifications.models import NotificationSubscription
from squid.core.persistence.unit_of_work import ExportSnapshots, export_snapshot
from squid.core.records.application.read_models import ALL_RECORDS, RecordListSort
from squid.core.search.domain import SearchRequest, SearchScope
from squid.core.submissions.models.reviews import BuildSubmission
from tests.support.build_edits import build_edit_session
from tests.support.creator_credits import publish_credits


async def test_download_membership_and_file_formats(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    sessions = migrated_session_factory
    async with sessions.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        creator_id = creator.id
    first, second = await publish_credits(sessions, ["Red", "Squid"], owner=creator_id)
    async with sessions.begin() as session:
        owner = await session.scalar(select(Build.submitter_account_id).where(Build.id == first.build_id))
        assert owner is not None
        session.add(
            NotificationSubscription(
                account_id=owner, kind=SubscriptionKind.CREATOR, creator_id=creator.public_account_id
            )
        )
        submission = await session.scalar(select(BuildSubmission).where(BuildSubmission.build_id == first.build_id))
        assert submission is not None
        submission.content = {"spec": {"description": "Submitted value"}, "private_installation": "sensitive"}

    def snapshots(actor: UserActor) -> ExportSnapshots[SqlAlchemyUnitOfWork]:
        return partial(export_snapshot, sessions, SqlAlchemyUnitOfWork, ActingContext.direct(actor))

    def accounts(account_id: int) -> AccountExports:
        actor = UserActor(account_id=account_id)
        return AccountExports(snapshots(actor), actor=actor)

    with (await accounts(owner).download(ExportFormat.JSON)).file as file:
        owner_json = json.load(file)["data"]
    assert owner_json["submissions"][0]["content"] == {"description": "Submitted value"}
    assert owner_json["credits"] == []
    (subscription,) = owner_json["notification_subscriptions"]
    assert subscription["creator_id"] == str(creator.public_account_id)
    assert subscription["record_id"] is None
    with (await accounts(creator_id).download(ExportFormat.JSON)).file as file:
        creator_json = json.load(file)
    archive = await accounts(creator_id).download(ExportFormat.CSV)
    with archive.file, ZipFile(archive.file) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["tables"] == creator_json["manifest"]["tables"]
        for name in ("credits", "submissions", "submitted_builds"):
            rows = list(csv.DictReader(StringIO(bundle.read(name + ".csv").decode()), quoting=csv.QUOTE_NOTNULL))
            assert rows == creator_json["data"][name]
    assert [credit["name"] for credit in creator_json["data"]["credits"]] == [first.name, second.name]
    assert creator_json["data"]["submissions"] == creator_json["data"]["submitted_builds"] == []

    actor = UserActor(account_id=owner)
    catalogue = CatalogueExports(snapshots(actor), Mock(), Mock(), actor=actor)
    async with build_edit_session(sessions) as session:
        more = [
            OtherBuild(submission_status=BuildStatus.APPROVED, submitter_account_id=owner, ai_generated=False)
            for _ in range(100)
        ]
        session.add_all(more)
        await session.flush()
        expected_ids = [str(build.id) for build in reversed(more)] + [str(first.build_id)]
    build_file = await catalogue.builds(
        ExportFormat.CSV,
        statuses=frozenset({BuildStatus.APPROVED}),
        submitter_account_id=owner,
        filters=BuildListFilters(),
        sort=BuildListSort.ID,
    )
    assert build_file.extension == "csv"
    with build_file.file as file:
        assert [row["id"] for row in csv.DictReader(StringIO(file.read().decode()))] == expected_ids
    records = await catalogue.records(ExportFormat.JSON, filters=ALL_RECORDS, sort=RecordListSort.ID)
    with records.file as file:
        assert "records" in json.load(file)["data"]
    search = await catalogue.search(ExportFormat.JSON, SearchRequest(query="absent", scope=SearchScope.ALL))
    with search.file as file:
        assert json.load(file)["data"]["search"] == []
