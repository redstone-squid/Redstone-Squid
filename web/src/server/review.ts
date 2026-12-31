import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import type { Client } from "@/generated/client";
import {
  hasReviewHistory,
  REVIEW_QUEUES,
  reviewCounts,
  reviewQueueHref,
  reviewRoute,
  type ReviewQueueKey,
  type ReviewTab,
} from "@/navigation/review";
import {
  catalogueReportList,
  creditClaimQueue,
  reviewQueueHistory,
  reviewQueueItems,
  submissionCorrectionInbox,
  submissionFormCurrent,
  submissionRevisionList,
  tagProposalsList,
  tagReviewList,
} from "@/generated/sdk.gen";
import type {
  CreditClaimReview,
  DraftSummaryResponse,
  PageAnchor,
  RecalculationProposalResponse,
  ReportGroupView,
  ReviewRecord,
  ReviewItem,
  ReviewedNameView,
  TagProposalDetail,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { load } from "./api";
import { pageLinks, readPageAddress } from "./pagination";
import { answerDecision, decisionNotice } from "./review-decisions";
import { loadTagChoices, loadTagManagement } from "./review-tags";
import { requireSession } from "./session";

/**
 * Loading for `/review`, which shows the queues listed whole. A posted decision goes to
 * `answerDecision`; the page renders again only if it failed.
 */

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;
type Address = { offset: number; page_size: number };

type Items = {
  attention: DraftSummaryResponse;
  corrections: RecalculationProposalResponse;
  reports: ReportGroupView;
  versions: ReviewItem;
  tags: ReviewedNameView;
  claims: CreditClaimReview;
};
type Page<T> = {
  items: T[];
  total: number;
  prev: PageAnchor | null;
  next: PageAnchor | null;
};
export type ReviewListing =
  | { [K in keyof Items]: { tab: K } & Page<Items[K]> }[keyof Items]
  | ({ tab: "history" } & Page<ReviewRecord>)
  | ({ tab: "proposals" } & Page<TagProposalDetail>);

export async function loadReviewQueue(context: Context) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const permissions = new Set(context.locals.session?.permissions ?? []);
  const navigation = reviewRoute.at(context.url);

  const { tab: asked, manage, status, item } = reviewRoute.read(context.url);
  const history = status !== undefined;
  if (history && context.request.method === "POST") throw new ApiError(405);

  // A failed decision renders the queue again with the reason, under the API's status.
  const outcome = context.request.method === "POST" ? await answerDecision(context) : null;
  if (outcome instanceof Response) return outcome;
  const failure = outcome;

  const counts = reviewCounts(context.locals.session?.counts.review_queues);
  const visible = REVIEW_QUEUES.filter((key) => Object.hasOwn(counts, key));
  const [first] = visible;
  if (first === undefined) throw new ApiError(403);
  // What was decided about catalogue issues is kept here, but they are decided on two other pages.
  const past = history && asked === "issues" && visible.includes("files");
  const queue = past
    ? "files"
    : (visible.find((key) => key === asked) ??
      visible.find((key) => (counts[key] ?? 0) > 0) ??
      first);
  const tab: ReviewTab | ReviewQueueKey = past ? "issues" : queue;
  if (tab === "submissions" || tab === "files" || tab === "questions")
    return context.redirect(reviewQueueHref(tab), 303);

  if (history && (!hasReviewHistory(tab) || (status !== "history" && tab !== "tags")))
    throw new ApiError(404);
  const address = readPageAddress(context.url.searchParams);
  const [listing, manifest, choices, management] = await Promise.all([
    loadListing(client, headers, {
      tab,
      address,
      status,
      item,
    }),
    tab === "attention" ? load(submissionFormCurrent({ client })) : null,
    !history && tab === "tags" ? loadTagChoices(context) : null,
    !history && tab === "tags" && manage !== undefined
      ? loadTagManagement(context, headers, manage)
      : null,
  ]);
  const { last, ...pagination } = pageLinks(context.url, address, listing);
  // Deciding the last item of the last page comes back to a page past the end.
  if (listing.items.length === 0 && address.offset > 0) {
    // Only ever go to an earlier page, so a wrong total cannot redirect forever.
    const page = last !== null && last.page <= address.offset / address.page_size ? last.page : 1;
    // Not `last.href`, which leaves out the decision's outcome.
    return context.redirect(navigation.update({ page: page === 1 ? null : page }), 303);
  }

  // A failed decision posts to the address of the one before it, whose outcome is old news.
  const { done = "", failed = 0, mapped } = failure === null ? reviewRoute.read(context.url) : {};
  const target =
    done === "tag-map" && choices
      ? Object.values(choices)
          .flat()
          .find((tag) => tag.key === mapped)
      : undefined;
  return {
    tab,
    counts,
    queue,
    listing,
    pagination,
    history,
    status,
    item,
    categories: Object.fromEntries(
      (manifest?.categories ?? []).map((item) => [item.code, item.label]),
    ),
    can: {
      approveTags: permissions.has("tag.proposal.approve"),
      rejectTags: permissions.has("tag.proposal.reject"),
      approveClaims: permissions.has("account.claim.approve"),
      rejectClaims: permissions.has("account.claim.reject"),
    },
    notice: target ? m.reviewTagMappedNamed({ tag: target.name }) : decisionNotice(done),
    unchanged: failed > 0 ? m.reviewTagFailed({ count: failed }) : null,
    failure,
    tagChoices: choices,
    management,
    canReassign: permissions.has("tag.proposal.archive"),
  };
}

type ListingQuery = {
  tab: ReviewTab;
  address: Address;
  /** A past view of the tab, such as its history; absent for the open queue. */
  status?: ReturnType<typeof reviewRoute.read>["status"];
  /** Only this item's history. */
  item?: number;
};

async function loadListing(
  client: Client,
  headers: { Cookie: string },
  { tab, address, status, item }: ListingQuery,
): Promise<ReviewListing> {
  const history = status !== undefined;
  if (tab === "tags" && status !== undefined && status !== "history") {
    return {
      tab: "proposals",
      ...(await load(
        tagProposalsList({
          client,
          headers,
          query: { ...address, status, sort: "newest" },
        }),
      )),
    };
  }
  if (history && tab !== "corrections") {
    return {
      tab: "history",
      ...(await load(
        reviewQueueHistory({
          client,
          headers,
          path: { queue_key: tab },
          query: { ...address, item },
        }),
      )),
    };
  }
  if (tab === "issues") throw new ApiError(404);
  const query = { ...address, sort: "oldest" as const };
  switch (tab) {
    case "attention": {
      return { tab, ...(await load(submissionCorrectionInbox({ client, headers, query }))) };
    }
    case "corrections": {
      return {
        tab,
        ...(await load(
          submissionRevisionList({
            client,
            headers,
            query: {
              ...query,
              sort: history ? "decided" : "oldest",
              status: history ? ["applied", "expired"] : ["pending"],
            },
          }),
        )),
      };
    }
    case "tags": {
      return { tab, ...(await load(tagReviewList({ client, headers, query: address }))) };
    }
    case "claims": {
      return { tab, ...(await load(creditClaimQueue({ client, headers, query }))) };
    }
    case "reports": {
      return {
        tab,
        ...(await load(
          catalogueReportList({
            client,
            headers,
            query: address,
          }),
        )),
      };
    }
    case "versions": {
      return {
        tab,
        ...(await load(
          reviewQueueItems({
            client,
            headers,
            path: { queue_key: tab },
            query: address,
          }),
        )),
      };
    }
  }
}
