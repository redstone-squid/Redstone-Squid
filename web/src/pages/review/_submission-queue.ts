import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import type { Client } from "@/generated/client";
import { queuedTitle, waitingSince, type QueueRow } from "@/features/catalogue/review/waiting";
import { changeRows } from "@/features/submissions/status";
import {
  reviewQueueItems,
  submissionCorrectionInbox,
  submissionRevisionApprove,
  submissionRevisionList,
} from "@/generated/sdk.gen";
import type {
  DraftSummaryResponse,
  RecalculationProposalResponse,
  ReviewItem,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { catalogueReference } from "@/locales/openings";
import { reviewReasonLabel, statusLabel } from "@/locales/review";
import { draftRoute } from "@/navigation/builds";
import { parseUuid } from "@/navigation/query";
import { reviewCounts, submissionQueueRoute } from "@/navigation/review";
import { load } from "@/server/api";
import { pageLinks, readPageAddress } from "@/server/pagination";
import { PostedForm } from "@/server/posted-form";
import { reviewListHidden } from "@/server/review-list";
import { requireSession, writeHeaders } from "@/server/session";
import { loadSubmission, type SubmissionOutcome } from "@/pages/submissions/_submission";

const PAGE_SIZE = 50;

const NOTICES = {
  approve: m.reviewDoneApproved,
  reject: m.reviewDoneRejected,
  request_changes: m.reviewDoneSentBack,
  converse: m.reviewDoneSent,
  vote: m.reviewDoneVoted,
  saved: m.reviewDoneSaved,
  applied: m.reviewLogEditApplied,
} satisfies Record<SubmissionOutcome | "saved" | "applied", () => string>;
const isOutcome = (value: string): value is keyof typeof NOTICES => Object.hasOwn(NOTICES, value);

type Row = Omit<QueueRow, "href">;

function submissionRow(item: ReviewItem): Row {
  const { id, build = null, submission: queued } = item;
  if (!queued) throw new Error("The submission queue holds something else.");
  const { kind, status, submitted_at: date } = queued.submission;
  return {
    id,
    build,
    title: queuedTitle(item),
    description: queued.reason === null ? statusLabel(status) : reviewReasonLabel(queued.reason),
    meta: [
      ...(kind === "edit" ? [m.submissionEdit()] : []),
      queued.reason === null ? m.submissionSubmittedOn({ date }) : waitingSince(date),
    ],
  };
}

const correctionRow = ({ id, build, expires_at }: RecalculationProposalResponse): Row => ({
  id,
  build,
  title: build ? catalogueReference(build.catalogue_name) : m.reviewUnmatched(),
  description: m.reviewLogEdit(),
  meta: [m.reviewExpires({ date: new Date(expires_at) })],
});

const draftRow = (draft: DraftSummaryResponse): Row => ({
  id: draft.id,
  build: null,
  title: draft.display_name ?? m.reviewDraftUntitled(),
  description: m.reviewStuckDraft(),
  meta: [waitingSince(draft.created_at)],
});

/** The other work staff owe a submission: build-log edits to apply and drafts stuck on an error. */
async function loadOthers(
  client: Client,
  headers: { Cookie: string },
  { corrections = 0, attention = 0 }: Record<string, number>,
) {
  const query = { page_size: PAGE_SIZE, sort: "oldest" as const };
  const [proposals, drafts] = await Promise.all([
    corrections > 0
      ? load(submissionRevisionList({ client, headers, query: { ...query, status: ["pending"] } }))
      : null,
    attention > 0 ? load(submissionCorrectionInbox({ client, headers, query })) : null,
  ]);
  return { proposals: proposals?.items ?? [], drafts: drafts?.items ?? [] };
}

/**
 * Loading for `/review/submissions`: a page of the queue and one of its items, the first unless
 * `item` names another. Deciding one opens the next. A submission that has left the queue still
 * opens, so a reply or a shared link keeps its place. Build-log edits and stuck drafts, which are
 * rare, follow the submissions of the first page.
 */
export async function loadSubmissionQueue(
  context: Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">,
) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const counts = context.locals.session?.counts.review_queues ?? {};
  if (!Object.hasOwn(counts, "submissions")) throw new ApiError(403);
  const { item, view, done = "", list } = submissionQueueRoute.read(context.url);
  const navigation = submissionQueueRoute.at(context.url);
  const hidden = reviewListHidden(context, list);

  // The queue moves while someone reads, so a form acts on the submission it was shown with and
  // never on whichever is first now.
  const posting = context.request.method === "POST";
  const posted = posting
    ? await PostedForm.read(context.request.clone()).then((form) =>
        parseUuid(form.optional("correction_id") ?? form.required("submission_id")),
      )
    : undefined;
  if (posting && posted === undefined) throw new ApiError(400);

  const address = readPageAddress(context.url.searchParams, PAGE_SIZE);
  const [listing, { proposals, drafts }] = await Promise.all([
    load(
      reviewQueueItems({
        client,
        headers,
        path: { queue_key: "submissions" },
        query: { ...address, view: view ?? "open" },
      }),
    ),
    loadOthers(client, headers, view === undefined ? counts : {}),
  ]);
  const { last, ...pagination } = pageLinks(context.url, address, listing);
  // Deciding the last item of the last page comes back to a page past the end.
  if (!posting && listing.items.length === 0 && address.offset > 0) {
    const page = last !== null && last.page <= address.offset / PAGE_SIZE ? last.page : 1;
    return context.redirect(navigation.update({ page: page === 1 ? null : page }), 303);
  }
  const href = (id: string | null) => navigation.update({ item: id, done: null, list: null });
  const others = address.offset === 0 ? proposals.map(correctionRow) : [];
  /** What opens here. A draft opens in its editor. */
  const rows = [...listing.items.map(submissionRow), ...others];
  const chosen = posted ?? parseUuid(item) ?? rows[0]?.id;
  const index = rows.findIndex(({ id }) => id === chosen);
  const previous = index > 0 ? rows[index - 1] : undefined;
  // From a submission no longer listed, Next goes back to the start.
  const next = rows[index + 1];
  const after = next ?? previous;

  const proposal = proposals.find(({ id }) => id === chosen);
  let failure: ApiError | undefined;
  if (posting && proposal) {
    const writes = writeHeaders(context);
    if (!writes) throw new ApiError(403);
    try {
      await load(
        submissionRevisionApprove({ client, headers: writes, path: { proposal_id: proposal.id } }),
      );
      return context.redirect(
        navigation.update({ item: after?.id ?? null, done: "applied", list: null }),
        303,
      );
    } catch (caught) {
      failure = ApiError.from(caught);
    }
  }
  const page =
    chosen === undefined || proposal
      ? null
      : await loadSubmission(context, chosen, {
          editing: true,
          landing: (outcome) => {
            const stays = outcome === "converse" || outcome === "vote";
            return navigation.update({
              item: stays ? chosen : (after?.id ?? null),
              done: outcome,
              list: null,
            });
          },
        });
  if (page instanceof Response) return page;
  return {
    counts: reviewCounts(counts),
    view,
    items: [
      ...rows.map((row) => ({ ...row, href: href(row.id) })),
      ...(address.offset === 0 ? drafts : []).map((draft) => ({
        ...draftRow(draft),
        href: draftRoute({ id: draft.id }).href(),
      })),
    ],
    pagination,
    submission: page,
    correction: proposal && {
      proposal,
      rows: changeRows(
        Object.keys({ ...proposal.before, ...proposal.after })
          .map((field) => ({
            field,
            before: proposal.before[field] ?? null,
            after: proposal.after[field] ?? null,
          }))
          .filter(({ before, after: now }) => JSON.stringify(before) !== JSON.stringify(now)),
      ),
      failure: failure && errorMessage(failure),
    },
    status: page?.status ?? failure?.status ?? 200,
    savedHref: navigation.update({ item: chosen ?? null, done: "saved", list: null }),
    chosen,
    current: rows[index],
    reason: listing.items[index]?.submission?.reason,
    position:
      index === -1
        ? null
        : { current: address.offset + index + 1, total: listing.total + proposals.length },
    previousHref: previous ? href(previous.id) : pagination.prevHref,
    nextHref: next ? href(next.id) : pagination.nextHref,
    hidden,
    toggleHref: navigation.update({ list: hidden ? "shown" : "hidden", done: null }),
    // A refused form posts to the address of the one before it, whose outcome is old news.
    notice: !posting && isOutcome(done) ? NOTICES[done]() : null,
  };
}
