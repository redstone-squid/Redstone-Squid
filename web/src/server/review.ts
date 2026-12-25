import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import type { Client } from "@/generated/client";
import { readReviewState, REVIEW_TABS, reviewRoute, type ReviewTab } from "@/navigation/review";
import {
  catalogueIssue,
  catalogueReportList,
  creditClaimQueue,
  reviewQueueHistory,
  reviewQueueItems,
  submissionCorrectionInbox,
  submissionFormCurrent,
  submissionRevisionList,
  tagProposalsList,
  tagReviewList,
  voteSessionList,
} from "@/generated/sdk.gen";
import type {
  CatalogueIssue,
  CreditClaimReview,
  DraftSummaryResponse,
  PageAnchor,
  RecalculationProposalResponse,
  ReportGroupView,
  ReviewRecord,
  ReviewItem,
  ReviewedNameView,
  ReviewVoteSummary,
  TagProposalDetail,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { load } from "./api";
import { pageHref, pageLinks, readPageAddress } from "./pagination";
import { answerDecision, decisionNotice } from "./review-decisions";
import { loadTagChoices, loadTagManagement } from "./review-tags";
import { requireSession } from "./session";

/**
 * Loading for `/review`, every queue waiting on staff, one tab each. A posted decision goes to
 * `answerDecision`; the page renders again only if it failed.
 */

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;
type Address = { offset: number; page_size: number };

type Items = {
  issues: CatalogueIssue;
  builds: ReviewVoteSummary;
  cases: ReviewItem;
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
  | { [K in ReviewTab]: { tab: K } & Page<Items[K]> }[ReviewTab]
  | ({ tab: "history" } & Page<ReviewRecord>)
  | ({ tab: "proposals" } & Page<TagProposalDetail>);

export async function loadReviewQueue(context: Context) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const permissions = new Set(context.locals.session?.permissions ?? []);
  const state = readReviewState(context.url.searchParams);
  const navigation = reviewRoute.at(context.url);

  const { manage, build, view, item } = reviewRoute.read(context.url);
  const history = view !== undefined;
  if (history && context.request.method === "POST") throw new ApiError(405);

  // A failed decision renders the queue again with the reason, under the API's status.
  const outcome = context.request.method === "POST" ? await answerDecision(context) : null;
  if (outcome instanceof Response) return outcome;
  const failure = outcome;

  const counts = context.locals.session?.counts.review_queues ?? {};
  const visible = REVIEW_TABS.filter((key) => Object.hasOwn(counts, key));
  const [first] = visible;
  if (first === undefined) throw new ApiError(403);

  const tab =
    (state.tab !== null && visible.includes(state.tab) ? state.tab : null) ??
    visible.find((key) => (counts[key] ?? 0) > 0) ??
    first;

  if (
    history &&
    (tab === "attention" ||
      (view === "waiting" && tab !== "cases") ||
      (view !== "waiting" && view !== "history" && tab !== "tags"))
  )
    throw new ApiError(404);
  const address = readPageAddress(context.url.searchParams, tab === "issues" && !history ? 1 : 20);
  if (!history && tab === "issues" && build !== undefined) {
    const issue = await load(catalogueIssue({ client, headers, path: { build_id: build } }));
    return context.redirect(navigation.update({ build: null, page: issue.position }), 303);
  }
  const [listing, manifest, choices, management] = await Promise.all([
    loadListing(client, headers, { tab, address, view, item, unvoted: !history && state.unvoted }),
    tab === "attention" ? load(submissionFormCurrent({ client })) : null,
    !history && tab === "tags" ? loadTagChoices(context) : null,
    !history && tab === "tags" && manage !== undefined
      ? loadTagManagement(context, headers, manage)
      : null,
  ]);
  const links = pageLinks(context.url, address, listing);
  // Deciding the last item of the last page comes back to a page past the end.
  if (listing.items.length === 0 && address.offset > 0) {
    // Only ever go to an earlier page, so a wrong total cannot redirect forever.
    const { last } = links;
    const page = last !== null && last.page <= address.offset / address.page_size ? last.page : 1;
    // Not `last.href`, which leaves out the decision's outcome.
    return context.redirect(navigation.update({ page: page === 1 ? null : page }), 303);
  }
  const pagination = {
    prevHref: listing.prev && pageHref(context.url, listing.prev, address.page_size),
    nextHref: listing.next && pageHref(context.url, listing.next, address.page_size),
    pages: links.pages,
    range: links.range,
    position: links.position,
  };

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
    tabs: visible.map((key) => ({
      key,
      count: m.reviewCount({ count: counts[key] ?? 0 }),
      href: reviewRoute.href({ query: { tab: key } }),
    })),
    listing,
    pagination,
    history,
    view,
    item,
    unvoted: !history && state.unvoted,
    filterHref: (unvoted: boolean) =>
      navigation.update({ unvoted: unvoted ? "1" : null, page: null, done: null }),
    categories: Object.fromEntries(
      (manifest?.categories ?? []).map((item) => [item.code, item.label]),
    ),
    can: {
      approveTags: permissions.has("tag.proposal.approve"),
      rejectTags: permissions.has("tag.proposal.reject"),
      approveClaims: permissions.has("account.claim.approve"),
      rejectClaims: permissions.has("account.claim.reject"),
    },
    notice:
      done === "processing"
        ? m.issueProcessing()
        : target
          ? m.reviewTagMappedNamed({ tag: target.name })
          : decisionNotice(done),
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
  view?: ReturnType<typeof reviewRoute.read>["view"];
  /** Only this item's history. */
  item?: number;
  unvoted: boolean;
};

async function loadListing(
  client: Client,
  headers: { Cookie: string },
  { tab, address, view, item, unvoted }: ListingQuery,
): Promise<ReviewListing> {
  const history = view !== undefined;
  if (tab === "tags" && view !== undefined && view !== "history" && view !== "waiting") {
    return {
      tab: "proposals",
      ...(await load(
        tagProposalsList({
          client,
          headers,
          query: { ...address, status: view, sort: "newest" },
        }),
      )),
    };
  }
  if (history && tab !== "builds" && tab !== "corrections") {
    return {
      tab: "history",
      ...(await load(
        reviewQueueHistory({
          client,
          headers,
          path: { queue_key: tab },
          query: { ...address, item, waiting: view === "waiting" },
        }),
      )),
    };
  }
  const query = { ...address, sort: "oldest" as const };
  switch (tab) {
    case "issues": {
      const page = await load(
        reviewQueueItems({ client, headers, path: { queue_key: tab }, query: address }),
      );
      const item = page.items[0];
      const items = item
        ? [
            await load(
              catalogueIssue({ client, headers, path: { build_id: Number(item.subject_id) } }),
            ),
          ]
        : [];
      return { tab, ...page, items };
    }
    case "builds": {
      return {
        tab,
        ...(await load(
          voteSessionList({
            client,
            headers,
            query: {
              ...query,
              sort: history ? "decided" : "oldest",
              status: history ? ["closed"] : ["open"],
              kind: ["build", "build_edit"],
              not_voted_by_me: unvoted || undefined,
            },
          }),
        )),
      };
    }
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
    case "cases":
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
