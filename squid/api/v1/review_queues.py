"""Discover accessible review queues and report published builds and records."""

from typing import Literal, Self
from uuid import UUID

from litestar import Request, Response, Router, get, post
from litestar.params import FromPath, FromQuery, JSONBody
from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from squid.api.contract import ANONYMOUS, DEVICE, WEB, WEB_WRITE, browser_only, contract, transport_only
from squid.api.dependencies import Application, CurrentCaller
from squid.api.i18n import locale_for_request
from squid.api.idempotency import reserve_idempotent_before_request
from squid.api.pagination import CursorParam, OffsetParam, Page, PageSizeParam, resolve_selector
from squid.api.private_responses import PRIVATE_RESPONSE
from squid.api.security import requires
from squid.core.accounts.domain import IdentityProvider
from squid.core.attachments.service import preview_type
from squid.core.builds.application.issues import ReviewBatch, ReviewCandidate, published_build
from squid.core.builds.application.moderation import IssueSource
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.application.review_groups import CleanupQuestion, ReviewIndex
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.models import Door
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.conversations.domain import MESSAGE_LIMIT
from squid.core.conversations.reasons import ReasonChoice
from squid.core.errors import NotFoundError
from squid.core.media.domain.jobs import OriginalState
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
    REPORT_LIST,
    REPORT_RESOLVE,
    REPORT_SUBMIT,
)
from squid.core.reports.application import ReportCase
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport
from squid.core.review_queues import REVIEW_QUEUES, ReviewItem, ReviewRecord, SubmissionQueue
from squid.core.submissions.application.build_splits import BuildSplits, SplitFile
from squid.core.submissions.application.reviews import ReviewView
from squid.core.versions.domain import Edition


class QueueLinks(BaseModel):
    key: str
    pending_path: str | None
    history_path: str | None
    submit_path: str | None


class ReportInput(BaseModel):
    build_id: int = Field(gt=0)
    kind: ReportKind
    note: str | None = Field(default=None, max_length=2000)
    category: BuildKind | None = None
    """Required for wrong_category: where the build belongs instead."""
    human_proof: str | None = Field(default=None, max_length=2048)
    """A Cloudflare Turnstile token. Required without a sign-in."""


class RecordReportInput(BaseModel):
    note: str = Field(min_length=1, max_length=2000)
    """The build that should hold the record: a link, or a description when nobody has submitted it."""
    human_proof: str | None = Field(default=None, max_length=2048)
    """A Cloudflare Turnstile token. Required without a sign-in."""


class Report(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: ReportKind
    category: BuildKind | None
    note: str | None
    created_at: Instant


class GroupedReport(Report):
    reporter: str | None
    """The reporter's Discord name, or null for a signed-out visitor or an account that is gone or has none."""
    cleanup_revision: int | None = None
    """The build revision inspected when the description cleanup queued this review."""


class ReportedRecord(BaseModel):
    record_id: int
    catalogue_name: CatalogueName
    edition: Edition
    holder_builds: list[PublicBuildSummary]


class ReportGroupView(BaseModel):
    """Every open report of one kind on one build or record. Resolving closes them together.

    `record` is set for better-build reports and `build` for every other kind.
    """

    build: PublicBuildSummary | None
    record: ReportedRecord | None
    kind: ReportKind
    reports: list[GroupedReport]

    @classmethod
    def from_case(cls, case: ReportCase) -> Self:
        def reporter(report: CatalogueReport) -> str | None:
            account = case.reporter(report)
            identity = None if account is None else account.most_recent_identity_for(IdentityProvider.DISCORD)
            return None if identity is None else identity.private_name

        record = case.record
        return cls(
            build=None if case.build is None else PublicBuildSummary.from_build(case.build),
            record=None
            if record is None
            else ReportedRecord(
                record_id=record.record_id,
                catalogue_name=record.catalogue_name,
                edition=record.edition,
                holder_builds=list(record.holder_builds),
            ),
            kind=case.group.kind,
            reports=[
                GroupedReport(
                    **Report.model_validate(r).model_dump(), reporter=reporter(r), cleanup_revision=r.cleanup_revision
                )
                for r in case.group.reports
            ],
        )


class TakeDown(BaseModel):
    reasons: list[ReasonChoice] = Field(default_factory=list, max_length=10)
    message: str | None = Field(default=None, max_length=MESSAGE_LIMIT)
    """Why the build was taken down, written to its maintainers."""


class Resolution(BaseModel):
    outcome: Literal[ReportStatus.ACTIONED, ReportStatus.DISMISSED]


@get("/", operation_id="review_queue_list", security=[WEB, DEVICE], opt=contract(cli=transport_only()))
async def list_queues(caller: CurrentCaller, application: Application) -> list[QueueLinks]:
    """List queue operations available to this account and credential."""
    caller.require_account_id()
    result = []
    for queue in REVIEW_QUEUES:
        pending = queue.pending_path if await caller.allows(application.permissions, queue.read) else None
        submit = (
            queue.submit_path if queue.submit and await caller.allows(application.permissions, queue.submit) else None
        )
        if pending or submit:
            result.append(
                QueueLinks(
                    key=queue.key,
                    pending_path=pending,
                    history_path=queue.history_path if pending else None,
                    submit_path=submit,
                )
            )
    return result


@post(
    "/reports",
    operation_id="catalogue_report_submit",
    security=[ANONYMOUS, WEB_WRITE, DEVICE],
    guards=[requires(REPORT_SUBMIT)],
    opt=contract(cli=transport_only(), scopes=(REPORT_SUBMIT.name,)),
    before_request=reserve_idempotent_before_request,
)
async def submit_report(caller: CurrentCaller, application: Application, data: JSONBody[ReportInput]) -> int:
    """Report a published build and return the report ID.

    Reporting the same build for the same reason again updates your open report. Without a
    sign-in, send `human_proof`; each such report is filed anew.
    """
    return await application.catalogue_reports.submit(
        data.build_id, data.kind, note=data.note, category=data.category, human_proof=data.human_proof
    )


@post(
    "/reports/records/{record_id:int}",
    operation_id="catalogue_report_submit_record",
    security=[ANONYMOUS, WEB_WRITE, DEVICE],
    guards=[requires(REPORT_SUBMIT)],
    opt=contract(cli=transport_only(), scopes=(REPORT_SUBMIT.name,)),
    before_request=reserve_idempotent_before_request,
)
async def submit_record_report(
    caller: CurrentCaller, application: Application, record_id: FromPath[int], data: JSONBody[RecordReportInput]
) -> int:
    """Report that another build should hold a record and return the report ID.

    Reporting the same record again updates your open report. Without a sign-in, send
    `human_proof`; each such report is filed anew.
    """
    return await application.catalogue_reports.submit_for_record(record_id, data.note, human_proof=data.human_proof)


@post(
    "/reports/records/{record_id:int}/resolve",
    operation_id="catalogue_report_resolve_record",
    security=[WEB_WRITE, DEVICE],
    guards=[requires(REPORT_RESOLVE)],
    opt=contract(cli=transport_only(), scopes=(REPORT_RESOLVE.name,)),
    before_request=reserve_idempotent_before_request,
    status_code=204,
)
async def resolve_record_reports(
    caller: CurrentCaller, application: Application, record_id: FromPath[int], data: JSONBody[Resolution]
) -> None:
    """Close every open report on the record."""
    caller.require_account_id()
    await application.catalogue_reports.resolve_record(record_id, data.outcome)


@get(
    "/reports",
    operation_id="catalogue_report_list",
    security=[WEB, DEVICE],
    guards=[requires(REPORT_LIST)],
    opt=contract(cli=transport_only(), scopes=(REPORT_LIST.name,)),
)
async def open_reports(
    caller: CurrentCaller,
    application: Application,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
) -> Page[ReportGroupView]:
    """Page open reports grouped by build or record and kind, oldest first."""
    caller.require_account_id()
    cases = await application.catalogue_reports.open_cases(resolve_selector(offset=offset, cursor=cursor), page_size)
    return Page.from_domain(cases, ReportGroupView.from_case)


@get(
    "/reports/builds/{build_id:int}",
    operation_id="catalogue_report_list_build",
    security=[WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def build_reports(caller: CurrentCaller, application: Application, build_id: FromPath[int]) -> list[Report]:
    """Read the open reports on a build you maintain or moderate."""
    caller.require_account_id()
    return [Report.model_validate(r) for r in await application.catalogue_reports.open_for_build(build_id)]


@post(
    "/reports/builds/{build_id:int}/{kind:str}/resolve",
    operation_id="catalogue_report_resolve",
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    before_request=reserve_idempotent_before_request,
    status_code=204,
)
async def resolve_reports(
    caller: CurrentCaller,
    application: Application,
    build_id: FromPath[int],
    kind: FromPath[ReportKind],
    data: JSONBody[Resolution],
) -> None:
    """Close every open report of this kind on the build.

    Maintainers may settle incorrect-data reports on their own builds.
    """
    caller.require_account_id()
    await application.catalogue_reports.resolve_build(build_id, kind, data.outcome)


@post(
    "/reports/builds/{build_id:int}/take-down",
    operation_id="catalogue_report_take_down",
    security=[WEB_WRITE, DEVICE],
    guards=[requires(BUILD_SUBMISSION_REJECT)],
    opt=contract(cli=transport_only(), scopes=(BUILD_SUBMISSION_REJECT.name,)),
    before_request=reserve_idempotent_before_request,
    status_code=204,
)
async def take_down(
    caller: CurrentCaller, application: Application, build_id: FromPath[int], data: JSONBody[TakeDown]
) -> None:
    """Reject a published build and close every open report on it."""
    caller.require_account_id()
    await application.catalogue_reports.take_down(build_id, data.reasons, data.message)


@get(
    "/{queue_key:str}/items",
    operation_id="review_queue_items",
    security=[WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def list_items(
    queue_key: FromPath[str],
    caller: CurrentCaller,
    application: Application,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
    view: FromQuery[ReviewView] = ReviewView.OPEN,
) -> Page[ReviewItem]:
    """Page the queue's pending items, oldest first. Doors missing facts start with those that miss the most.

    Submissions also have `view=author`, for those staff sent back, and `view=decided`.
    """
    caller.require_account_id()
    for queue in REVIEW_QUEUES:
        if queue.key == queue_key:
            await caller.require(application.permissions, queue.read)
            if view is not ReviewView.OPEN:
                if not isinstance(queue, SubmissionQueue):
                    raise NotFoundError
                return Page.from_domain(
                    await queue.submissions(
                        application, view, resolve_selector(offset=offset, cursor=cursor), page_size
                    )
                )
            return Page.from_domain(
                await queue.items(
                    application,
                    resolve_selector(offset=offset, cursor=cursor),
                    page_size,
                    actor=caller.context().effective,
                )
            )
    raise NotFoundError


@get(
    "/{queue_key:str}/history",
    operation_id="review_queue_history",
    security=[WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def list_history(
    queue_key: FromPath[str],
    caller: CurrentCaller,
    application: Application,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
    item: FromQuery[int | None] = None,
) -> Page[ReviewRecord]:
    """Page past decisions, newest first."""
    caller.require_account_id()
    for queue in REVIEW_QUEUES:
        if queue.key == queue_key:
            await caller.require(application.permissions, queue.read)
            return Page.from_domain(
                await application.review_history.page(
                    queue,
                    resolve_selector(offset=offset, cursor=cursor),
                    page_size,
                    item=item,
                )
            )
    raise NotFoundError


class IssueAttachment(BaseModel):
    state: OriginalState
    """Whether the file can be published yet, or why it never can."""
    identity: str
    shared_with: list[int] = Field(default_factory=list)
    filename: str
    detail: str
    mime: str | None


class CatalogueIssue(BaseModel):
    category: BuildKind
    convention: TimingConvention | None = None
    fixed: bool = True
    id: int
    revision: int
    title: str
    description: str | None
    credits: list[str]
    timings: dict[str, int]
    position: int
    width: int | None
    height: int | None
    depth: int | None
    reported: int | None
    calculated: int | None
    conflict: bool
    notes: list[str]
    questions: list[CleanupQuestion]
    sources: list[IssueSource]
    attachments: list[IssueAttachment]
    images: list[str]
    videos: list[str]


@get(
    "/catalogue-issues/{build_id:int}",
    operation_id="catalogue_issue",
    security=[WEB, DEVICE],
    guards=[requires(BUILD_SUBMISSION_EDIT)],
    opt=contract(cli=transport_only(), scopes=(BUILD_SUBMISSION_EDIT.name,)),
)
async def catalogue_issue(application: Application, caller: CurrentCaller, build_id: FromPath[int]) -> CatalogueIssue:
    """Read the evidence for a published catalogue issue."""
    caller.require_account_id()
    build = await published_build(application.builds, build_id)
    evidence = await application.build_moderation.issue_evidence(build)
    gallery = await application.published_build_media.gallery(build) if application.published_build_media else []
    size = build.pictured_size
    return CatalogueIssue(
        category=build.category,
        convention=build.timing_convention,
        fixed=not isinstance(build, Door) or build.scaling is None,
        id=build_id,
        revision=build.revision,
        title=build.catalogue_name.reference,
        description=build.description,
        credits=list(build.creators_ign),
        timings={field: ticks for field, ticks, _ in build.timings()},
        position=evidence.position,
        width=size.dimensions[0],
        height=size.dimensions[1],
        depth=size.dimensions[2],
        reported=size.reported_volume,
        calculated=size.calculated_volume,
        conflict=size.volume_conflict,
        notes=build.extra_info.get("inference_review_notes", []),
        questions=evidence.questions,
        sources=evidence.sources,
        attachments=[
            IssueAttachment(
                state=evidence.files[f["attachment_id"]],
                identity=f["attachment_id"],
                shared_with=evidence.shared[f["attachment_id"]],
                filename=f["filename"],
                detail=f["detail"],
                mime=preview_type(f["filename"]),
            )
            for f in build.extra_info.get("attachment_failures", [])
        ],
        images=[m.medium_url or m.url for m in gallery if m.kind == "image" and m.url != m.source_url],
        videos=[m.url for m in gallery if m.kind == "video" and m.url != m.source_url],
    )


@get(
    "/catalogue-issues/{build_id:int}/files/{index:int}/{revision:int}",
    operation_id="catalogue_issue_file",
    security=[WEB, DEVICE],
    guards=[requires(BUILD_SUBMISSION_EDIT)],
    opt=contract(cli=transport_only(), scopes=(BUILD_SUBMISSION_EDIT.name,)),
    media_type="application/octet-stream",
)
async def issue_file(
    application: Application,
    caller: CurrentCaller,
    build_id: FromPath[int],
    index: FromPath[int],
    revision: FromPath[int],
) -> Response[bytes]:
    """Preview a verified original still awaiting a decision at this revision."""
    caller.require_account_id()
    build = await published_build(application.builds, build_id)
    files = build.extra_info.get("attachment_failures", [])
    if revision != build.revision or not 0 <= index < len(files):
        raise NotFoundError
    item = files[index]
    mime = preview_type(item["filename"])
    if not mime:
        raise NotFoundError
    try:
        data = await application.build_moderation.attachments.read(item["attachment_id"], item["filename"])
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise NotFoundError from error
    return Response(
        data, media_type=mime, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
    )


class DuplicateDecision(BaseModel):
    keep_revision: int = Field(ge=1)
    duplicate_revision: int = Field(ge=1)


@post(
    "/duplicates/{keep:int}/{duplicate:int}",
    operation_id="catalogue_merge_duplicate",
    security=[WEB_WRITE, DEVICE],
    guards=[requires(BUILD_SUBMISSION_EDIT), requires(BUILD_SUBMISSION_REJECT)],
    opt=contract(cli=transport_only(), scopes=(BUILD_SUBMISSION_EDIT.name, BUILD_SUBMISSION_REJECT.name)),
    before_request=reserve_idempotent_before_request,
    status_code=204,
)
async def merge_duplicate(
    application: Application,
    caller: CurrentCaller,
    keep: FromPath[int],
    duplicate: FromPath[int],
    data: JSONBody[DuplicateDecision],
) -> None:
    """Copy credits and reject the duplicate, preserving each build's evidence and history."""
    caller.require_account_id()
    await application.build_moderation.merge_revisions(keep, duplicate, data.keep_revision, data.duplicate_revision)


class ReviewReceipt(BaseModel):
    receipt: UUID


@get(
    "/catalogue",
    operation_id="catalogue_review_index",
    security=[WEB, DEVICE],
    guards=[requires(BUILD_SUBMISSION_EDIT)],
    opt=contract(cli=transport_only(), scopes=(BUILD_SUBMISSION_EDIT.name,)),
)
async def review_index(application: Application, caller: CurrentCaller) -> ReviewIndex:
    """Group open evidence for staff review."""
    caller.require_account_id()
    return await application.build_moderation.review_index()


@post(
    "/catalogue/save",
    operation_id="catalogue_review_save",
    security=[WEB_WRITE, DEVICE],
    guards=[requires(BUILD_SUBMISSION_EDIT)],
    opt=contract(cli=transport_only(), scopes=(BUILD_SUBMISSION_EDIT.name,)),
    before_request=reserve_idempotent_before_request,
    status_code=200,
)
async def review_save(application: Application, caller: CurrentCaller, data: JSONBody[ReviewBatch]) -> ReviewReceipt:
    """Save the whole selection, publishing each assigned file on its builds."""
    caller.require_account_id()
    return ReviewReceipt(receipt=await application.build_moderation.review_batch(data, application.builds))


@post(
    "/catalogue/candidate",
    operation_id="catalogue_review_candidate",
    security=[WEB_WRITE, DEVICE],
    guards=[requires(BUILD_SUBMISSION_EDIT)],
    opt=contract(cli=transport_only(), scopes=(BUILD_SUBMISSION_EDIT.name,)),
    before_request=reserve_idempotent_before_request,
    status_code=200,
)
async def review_candidate(
    application: Application, caller: CurrentCaller, data: JSONBody[ReviewCandidate]
) -> ReviewReceipt:
    """Add a published build to the candidates for one pending file."""
    caller.require_account_id()
    return ReviewReceipt(receipt=await application.build_moderation.add_candidate(data, application.builds))


class ReviewSplit(BaseModel):
    source: int = Field(gt=0)
    source_revision: int = Field(gt=0)
    files: list[SplitFile] = Field(max_length=50)
    """Unsorted files to attach to the new build. They stay open on their own builds until saved there."""
    draft_id: UUID
    """The new draft's ID. Sending the same one again resumes the split."""
    client_capabilities: list[str]


class SplitDraft(BaseModel):
    draft_id: UUID


@post(
    "/catalogue/split",
    operation_id="catalogue_review_split",
    security=[WEB_WRITE],
    guards=[requires(BUILD_SUBMISSION_EDIT)],
    opt=contract(cli=browser_only()),
    before_request=reserve_idempotent_before_request,
    status_code=200,
)
async def review_split(
    application: Application,
    caller: CurrentCaller,
    request: Request,
    data: JSONBody[ReviewSplit],
) -> SplitDraft:
    """Draft a new build from a published one, with its post and some of its unsorted files."""
    caller.require_account_id()
    editor = application.submission_finalization.editor
    if editor is None or application.media_jobs is None:
        raise NotFoundError
    draft = await BuildSplits(
        application.builds,
        editor,
        application.submission_drafts,
        application.media_jobs,
    ).start(
        data.source,
        data.source_revision,
        data.files,
        draft_id=data.draft_id,
        capabilities=frozenset(data.client_capabilities),
        locale=locale_for_request(request),
    )
    return SplitDraft(draft_id=draft.snapshot.id)


@post(
    "/catalogue/undo/{receipt:uuid}",
    operation_id="catalogue_review_undo",
    security=[WEB_WRITE, DEVICE],
    guards=[requires(BUILD_SUBMISSION_EDIT)],
    opt=contract(cli=transport_only(), scopes=(BUILD_SUBMISSION_EDIT.name,)),
    before_request=reserve_idempotent_before_request,
    status_code=204,
)
async def review_undo(application: Application, caller: CurrentCaller, receipt: FromPath[UUID]) -> None:
    """Undo your own batch if all its revisions are still current."""
    caller.require_account_id()
    await application.build_moderation.undo_reviews(receipt, application.builds)


router = Router(
    path="/review-queues",
    tags=["catalogue"],
    opt={PRIVATE_RESPONSE: True},
    route_handlers=[
        review_index,
        review_save,
        review_candidate,
        review_split,
        review_undo,
        merge_duplicate,
        catalogue_issue,
        issue_file,
        list_items,
        list_history,
        list_queues,
        submit_report,
        submit_record_report,
        open_reports,
        build_reports,
        resolve_reports,
        resolve_record_reports,
        take_down,
    ],
)
