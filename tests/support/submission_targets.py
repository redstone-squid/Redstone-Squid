"""Typed persistence fixtures for synchronized submission target tests."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildSpec, BuildStatus
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.form import CURRENT_SUBMISSION_SCHEMA_REVISION, SubmissionOrigin
from squid.core.builds.models import BUILD_CLASS_BY_CATEGORY, Build, Door, Extender
from squid.core.sponsors import PublicSponsor
from squid.core.submissions.application.finalization import ClaimedFinalizationJob, FinalizationUnitOfWork
from squid.core.submissions.domain import (
    NormalizedSubmission,
    SchematicRightsPolicy,
    SubmissionSchematicVisibility,
    SubmissionTags,
    VerifiedSubmissionArtifacts,
)
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import MinecraftVersion
from squid.core.versions.models import Version


async def seed_account_and_version(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """Persist one build owner and the exact Java version used by target fixtures."""
    async with session_factory.begin() as session:
        account = Account()
        session.add_all(
            [
                account,
                Version(
                    edition="Java",
                    label="1.21.0",
                    sort_order=102100,
                    data_version=3953,
                ),
            ]
        )
        await session.flush()
        return account.id


def submission_build(
    category: BuildKind,
    account_id: int,
    *,
    draft_id: UUID | None = None,
    sponsor: PublicSponsor | None = None,
) -> Build:
    """Construct a minimally persistable typed build for one category."""
    common: dict[str, Any] = {
        "submission_status": BuildStatus.PENDING,
        "submitter_account_id": account_id,
        "source_submission_draft_id": draft_id,
        "sponsor": sponsor,
        "display_name": "Workshop prototype" if draft_id is not None else None,
        "versions": ["Java 1.21.0"],
        "width": 3,
        "height": 4,
        "depth": 5,
    }
    if category is BuildKind.DOOR:
        return Door(**common, door_width=2, door_height=3, orientation="Door")
    if category is BuildKind.EXTENDER:
        return Extender(**common, orientation="Upward", extension_length=3, extender_type="Regular")
    return BUILD_CLASS_BY_CATEGORY[category](**common)


def normalized_submission(account_id: int, draft_id: UUID, source_version: str) -> NormalizedSubmission:
    """Construct the canonical general-category payload used by target tests, claiming `source_version`."""
    release = MinecraftVersion.parse(source_version)
    return NormalizedSubmission(
        source_draft_id=draft_id,
        owner_account_id=account_id,
        origin=SubmissionOrigin.WEB,
        schema_id="build_submission.v1",
        schema_revision=CURRENT_SUBMISSION_SCHEMA_REVISION,
        spec=BuildSpec(
            category=BuildKind.OTHER,
            display_name="Version integrity test",
            credits=tuple(name_credits(["Builder"], legacy=True)),
            dimensions=(3, 4, 5),
            compatibility=BuildCompatibility(
                (EditionClaims(release.edition, (ReleaseClaim("exact", release.number),)),)
            ),
        ),
        source_version=source_version,
        tags=SubmissionTags(),
        schematic_policy=SchematicRightsPolicy(
            visibility=SubmissionSchematicVisibility.REVIEWER_ONLY,
            license=None,
            rights_attested=False,
        ),
        ai_generated=False,
        sponsor_attribution=False,
        artifacts=VerifiedSubmissionArtifacts(),
    )


async def claim_submission(
    factory: UnitOfWorkFactory[FinalizationUnitOfWork], *, now: Instant
) -> ClaimedFinalizationJob:
    """Reserve and load the next valid attempt in separate worker transactions."""
    async with factory() as uow:
        lease = await uow.finalization_jobs.claim_next(now=now)
        assert lease is not None
        await uow.commit()
    async with factory() as uow:
        job = await uow.finalization_jobs.load_claim(lease)
        assert job is not None
        return job
