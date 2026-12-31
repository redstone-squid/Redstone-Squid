import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { reviewQueueItems } from "@/generated/sdk.gen";
import * as m from "@/locales/messages.gen";
import { parseUuid } from "@/navigation/query";
import { reviewCounts, submissionQueueRoute } from "@/navigation/review";
import { load } from "@/server/api";
import { pageLinks, readPageAddress } from "@/server/pagination";
import { PostedForm } from "@/server/posted-form";
import { reviewListHidden } from "@/server/review-list";
import { requireSession } from "@/server/session";
import { loadSubmission, type SubmissionOutcome } from "@/pages/submissions/_submission";

const PAGE_SIZE = 50;

const NOTICES = {
  approve: m.reviewDoneApproved,
  reject: m.reviewDoneRejected,
  request_changes: m.reviewDoneSentBack,
  converse: m.reviewDoneSent,
  vote: m.reviewDoneVoted,
  saved: m.reviewDoneSaved,
} satisfies Record<SubmissionOutcome | "saved", () => string>;
const isOutcome = (value: string): value is keyof typeof NOTICES => Object.hasOwn(NOTICES, value);

/**
 * Loading for `/review/submissions`: a page of the queue and one of its submissions, the first
 * unless `item` names another. Deciding one opens the next. A submission that has left the queue
 * still opens, so a reply or a shared link keeps its place.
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
    ? parseUuid((await PostedForm.read(context.request.clone())).required("submission_id"))
    : undefined;
  if (posting && posted === undefined) throw new ApiError(400);

  const address = readPageAddress(context.url.searchParams, PAGE_SIZE);
  const listing = await load(
    reviewQueueItems({
      client,
      headers,
      path: { queue_key: "submissions" },
      query: { ...address, view: view ?? "open" },
    }),
  );
  const { last, ...pagination } = pageLinks(context.url, address, listing);
  // Deciding the last item of the last page comes back to a page past the end.
  if (!posting && listing.items.length === 0 && address.offset > 0) {
    const page = last !== null && last.page <= address.offset / PAGE_SIZE ? last.page : 1;
    return context.redirect(navigation.update({ page: page === 1 ? null : page }), 303);
  }
  const href = (id: string | null) => navigation.update({ item: id, done: null, list: null });
  const chosen = posted ?? parseUuid(item) ?? listing.items[0]?.id;
  const index = listing.items.findIndex(({ id }) => id === chosen);
  const previous = index > 0 ? listing.items[index - 1] : undefined;
  // From a submission no longer listed, Next goes back to the start.
  const next = listing.items[index + 1];
  const after = next ?? previous;

  const page =
    chosen === undefined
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
    items: listing.items.map((row) => ({ ...row, href: href(row.id) })),
    pagination,
    submission: page,
    savedHref: navigation.update({ item: chosen ?? null, done: "saved", list: null }),
    current: index === -1 ? undefined : listing.items[index],
    position: index === -1 ? null : { current: address.offset + index + 1, total: listing.total },
    previousHref: previous ? href(previous.id) : pagination.prevHref,
    nextHref: next ? href(next.id) : pagination.nextHref,
    hidden,
    toggleHref: navigation.update({ list: hidden ? "shown" : "hidden", done: null }),
    // A refused form posts to the address of the one before it, whose outcome is old news.
    notice: !posting && isOutcome(done) ? NOTICES[done]() : null,
  };
}
