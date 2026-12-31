"""Preview availability across the two published build media sources."""

from collections.abc import Callable
from datetime import timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext
from squid.core.artifacts.infrastructure import LocalArtifactStore
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import MediaTypeLiteral
from squid.core.builds.form import SubmissionOrigin
from squid.core.builds.models import BuildLink, OtherBuild
from squid.core.media.application.build_media import PublishedBuildMedia, PublishedMediaItem
from squid.core.media.application.image_mirrors import LinkedVideo
from squid.core.media.domain import MediaKind
from squid.core.media.domain.jobs import MediaArtifactRole
from squid.core.media.models import (
    BuildImageMirror,
    ImageMirrorHostCooldown,
    MediaArtifactObjectRecord,
    MediaArtifactRecord,
    MediaUploadRecord,
)
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.domain.finalization import FinalizationJobStatus
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.finalization import (
    SubmissionFinalizationJob,
    SubmissionFinalizationResult,
    SubmissionReceiptMedia,
)
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import transact


async def _retained_build(
    session_factory: async_sessionmaker[AsyncSession],
    factory: Callable[[], SqlAlchemyUnitOfWork],
    kind: MediaKind,
    outputs: list[tuple[MediaArtifactRole, str, bytes]],
    links: tuple[tuple[MediaTypeLiteral, str], ...] = (),
) -> tuple[OtherBuild, UUID]:
    """Seed a pending build whose submission retained one upload with these artifacts."""
    draft_id, upload_id, job_id = uuid4(), uuid4(), uuid4()
    now = Instant.now()
    async with session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        owner_id = account.id
        session.add(
            SubmissionDraft(
                id=draft_id,
                owner_account_id=owner_id,
                category="other",
                schema_id="build_submission.v1",
                schema_revision=1,
                status=DraftStatus.EDITING,
                answers={},
                origin=SubmissionOrigin.WEB,
                expires_at=now.add(hours=1),
            )
        )
        await session.flush()
        _, source_type, source = outputs[0]
        session.add_all(
            [
                SubmissionFinalizationJob(
                    id=job_id,
                    draft_id=draft_id,
                    draft_revision=1,
                    payload={},
                    payload_sha256=sha256(b"payload").hexdigest(),
                    status=FinalizationJobStatus.COMPLETED,
                    completed_at=now,
                ),
                MediaUploadRecord(
                    id=upload_id,
                    draft_id=draft_id,
                    kind=kind,
                    source_object_key="source",
                    source_content_type=source_type,
                    source_byte_size=len(source),
                    source_sha256=sha256(source).hexdigest(),
                ),
            ]
        )
        await session.flush()
        for role, content_type, content in outputs:
            key = f"{upload_id}-{role}"
            digest = sha256(content).hexdigest()
            session.add(
                MediaArtifactObjectRecord(
                    object_key=key,
                    sha256=digest,
                    byte_size=len(content),
                    first_upload_id=upload_id,
                    last_upload_id=upload_id,
                )
            )
            await session.flush()
            session.add(
                MediaArtifactRecord(
                    upload_id=upload_id,
                    role=role,
                    object_key=key,
                    content_type=content_type,
                    byte_size=len(content),
                    sha256=digest,
                    width=640,
                    height=320,
                )
            )

    build = OtherBuild(submitter_account_id=owner_id, source_submission_draft_id=draft_id)
    build.links.extend(BuildLink(url=url, media_type=media_type) for media_type, url in links)
    async with factory() as uow, uow.builds.editing(actor="test_fixture", source="fixture"):
        await uow.builds.save(build)
        await uow.commit()
    async with session_factory.begin() as session:
        session.add(SubmissionFinalizationResult(job_id=job_id, build_id=build.id))
        await session.flush()
        session.add(SubmissionReceiptMedia(job_id=job_id, upload_id=upload_id))
    return build, upload_id


async def _approve(factory: Callable[[], SqlAlchemyUnitOfWork], build_id: int) -> None:
    async with factory() as uow, uow.builds.editing(actor="test_fixture", source="fixture"):
        pending = await uow.builds.get_for_update(build_id)
        assert pending is not None
        await uow.builds.approve(pending)
        await uow.commit()


async def test_link_and_retained_previews_reach_the_same_gallery(
    migrated_session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    base_url = "https://media.example"
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, media_base_url=base_url)
    media = PublishedBuildMedia(factory, LocalArtifactStore(tmp_path), public_base_url=base_url)
    context = ActingContext.worker("build-image-previews")
    digest = sha256(b"image").hexdigest()
    build, upload_id = await _retained_build(
        migrated_session_factory,
        factory,
        MediaKind.IMAGE,
        [(MediaArtifactRole.OUTPUT, "image/png", b"image")],
        (("image", "https://example.com/linked.png"), ("video", "https://youtu.be/8j1c4iGM3yI")),
    )

    (claim,) = await transact(factory, lambda uow: uow.media_jobs.claim_retained_previews(), commit=True)
    assert claim.sha256 == digest
    await transact(
        factory, lambda uow: uow.media_jobs.store_retained_previews(claim, b"square", b"medium"), commit=True
    )
    assert await transact(factory, lambda uow: uow.media_jobs.claim_retained_previews(), commit=True) == []

    linked = await transact(factory, lambda uow: uow.image_mirrors.claim_thumbnail(), commit=True)
    assert linked is not None
    linked_claim, _ = linked
    linked_url = f"{base_url}/v1/builds/{build.id}/images/{linked_claim.id}/thumbnail"
    await transact(
        factory,
        lambda uow: uow.image_mirrors.store_previews(linked_claim, b"linked square", b"linked medium", linked_url),
        commit=True,
    )

    loaded = await transact(factory, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    thumbnails = [item.thumbnail_url for item in await media.gallery(loaded)]
    # Until approval, only a caller that checked the viewer reads the previews.
    assert await media.retained_preview_content(build.id, upload_id, medium=False) is None
    assert await media.retained_preview_content(build.id, upload_id, medium=False, unreviewed=True) == b"square"
    assert await media.thumbnail_content(build.id, linked_claim.id, medium=False) is None
    assert await media.thumbnail_content(build.id, linked_claim.id, medium=False, unreviewed=True) == b"linked square"

    await _approve(factory, build.id)

    loaded = await transact(factory, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    gallery = await media.gallery(loaded)
    assert [item.thumbnail_url for item in gallery] == thumbnails
    assert [item.thumbnail_url for item in gallery] == [
        f"{base_url}/v1/builds/{build.id}/media/{upload_id}/thumbnail",
        linked_url,
        "https://i.ytimg.com/vi/8j1c4iGM3yI/hqdefault.jpg",
    ]
    assert gallery[0].content_type == "image/png"
    assert gallery[2].embed_url == "https://www.youtube-nocookie.com/embed/8j1c4iGM3yI"
    assert PublicBuildSummary.from_build(loaded).preview == gallery[0].as_preview()
    assert await media.retained_preview_content(build.id, upload_id, medium=False) == b"square"
    assert await media.retained_preview_content(build.id, upload_id, medium=True) == b"medium"
    assert await media.retained_preview_content(build.id + 1, upload_id, medium=True) is None


async def test_video_only_builds_are_previewed_by_their_thumbnail(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    base_url = "https://media.example"
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, media_base_url=base_url)
    build, upload_id = await _retained_build(
        migrated_session_factory,
        factory,
        MediaKind.VIDEO,
        [
            (MediaArtifactRole.OUTPUT, "video/mp4", b"video"),
            (MediaArtifactRole.VIDEO_THUMBNAIL, "image/jpeg", b"thumbnail"),
        ],
    )
    await _approve(factory, build.id)

    (claim,) = await transact(factory, lambda uow: uow.media_jobs.claim_retained_previews(), commit=True)
    assert claim.sha256 == sha256(b"thumbnail").hexdigest()
    loaded = await transact(factory, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    assert PublicBuildSummary.from_build(loaded).preview is None

    await transact(
        factory, lambda uow: uow.media_jobs.store_retained_previews(claim, b"square", b"medium"), commit=True
    )
    loaded = await transact(factory, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    preview = PublicBuildSummary.from_build(loaded).preview
    assert preview is not None
    assert (preview.kind, preview.url) == (
        "video",
        f"{base_url}/v1/builds/{build.id}/media/{upload_id}/thumbnail?size=medium",
    )


async def test_a_looked_up_short_link_plays_and_previews_the_build(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    async with migrated_session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        account_id = account.id
    build = OtherBuild(submitter_account_id=account_id)
    build.replace_links("video", ["https://b23.tv/a1B2c3D"])
    async with factory() as uow, uow.builds.editing(actor="test_fixture", source="fixture"):
        await uow.builds.save(build)
        await uow.commit()
    await _approve(factory, build.id)
    assert await transact(factory, lambda uow: uow.image_mirrors.claim_thumbnail(), commit=True) is None

    claim = await transact(factory, lambda uow: uow.image_mirrors.claim_video(), commit=True)
    assert claim is not None
    video = LinkedVideo("https://www.bilibili.com/video/BV1xx411c7mD?p=2", "Fast door", "https://i0.hdslb.com/a.jpg")
    await transact(factory, lambda uow: uow.image_mirrors.store_video(claim, video), commit=True)
    assert await transact(factory, lambda uow: uow.image_mirrors.claim_video(), commit=True) is None

    pending = await transact(factory, lambda uow: uow.image_mirrors.claim_thumbnail(), commit=True)
    assert pending is not None
    cover, _ = pending
    assert cover.url == video.cover_url

    # A rate limit pauses the host without using up one of the preview's attempts.
    await transact(
        factory,
        lambda uow: uow.image_mirrors.back_off_preview(cover, "i0.hdslb.com", timedelta(hours=1)),
        commit=True,
    )
    async with migrated_session_factory.begin() as session:
        await session.execute(update(BuildImageMirror).values(thumbnail_retry_at=None))
    assert await transact(factory, lambda uow: uow.image_mirrors.claim_thumbnail(), commit=True) is None
    async with migrated_session_factory.begin() as session:
        await session.execute(delete(ImageMirrorHostCooldown))
    assert await transact(factory, lambda uow: uow.image_mirrors.claim_thumbnail(), commit=True) == pending
    thumbnail = "https://media.example/thumbnail"
    await transact(
        factory, lambda uow: uow.image_mirrors.store_previews(cover, b"square", b"medium", thumbnail), commit=True
    )

    loaded = await transact(factory, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    (item,) = PublishedMediaItem.linked(loaded)
    assert (item.title, item.thumbnail_url) == ("Fast door", thumbnail)
    assert item.embed_url == "https://player.bilibili.com/player.html?bvid=BV1xx411c7mD&autoplay=0&p=2"
    preview = PublicBuildSummary.from_build(loaded).preview
    assert preview is not None
    assert preview.url == f"{thumbnail}?size=medium"
    assert (
        await transact(factory, lambda uow: uow.media_jobs.thumbnail_content(build.id, cover.id, medium=True))
        == b"medium"
    )
