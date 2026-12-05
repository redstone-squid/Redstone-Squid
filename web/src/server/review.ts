import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import { readReviewState, reviewRoute, type ReviewTab } from "@/navigation/review";
import {
  catalogueReportList,
  catalogueReportResolve,
  catalogueReportResolveRecord,
  catalogueReportTakeDown,
  creditClaimApprove,
  creditClaimQueue,
  creditClaimReject,
  reviewQueueItems,
  reviewQueueList,
  submissionCorrectionInbox,
  submissionFormCurrent,
  submissionRevisionList,
  tagProposalApprove,
  tagProposalReject,
  tagProposalsList,
  voteSessionList,
} from "@/generated/sdk.gen";
import type {
  CreditClaimReview,
  DraftSummaryResponse,
  PageAnchor,
  RecalculationProposalResponse,
  ReportGroupView,
  ReportKind,
  ReviewItem,
  ReviewVoteSummary,
  TagProposalDetail,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { load } from "./api";
import { pageHref, pageLinks, readPageAddress } from "./pagination";
import { requireSession, writeHeaders } from "./session";

/**
 * Loading for `/review`, every queue waiting on staff, one tab each. The loader answers the
 * page's decision forms with a redirect back to the same tab and page, or returns what the
 * page renders.
 */

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;
type Address = { offset: number; page_size: number };

type Items = {
  builds: ReviewVoteSummary;
  attention: DraftSummaryResponse;
  corrections: RecalculationProposalResponse;
  reports: ReportGroupView;
  versions: ReviewItem;
  tags: TagProposalDetail;
  claims: CreditClaimReview;
};
/** `total` is null for queues the API pages without counting. */
type Page<T> = {
  items: T[];
  total: number | null;
  prev: PageAnchor | null;
  next: PageAnchor | null;
};
export type ReviewListing = { [K in ReviewTab]: { tab: K } & Page<Items[K]> }[ReviewTab];

// Kinds whose reports name a build; better-build reports name a record and post `record_id`.
const BUILD_REPORT_KINDS: readonly ReportKind[] = ["incorrect_data", "wrong_category", "invalid"];

/** Confirmations for the `done` query a decision redirects with. */
const DONE = {
  "report-fixed": { tab: "reports", notice: m.reportsFixedDone },
  "report-dismissed": { tab: "reports", notice: m.reportsDismissedDone },
  "report-take-down": { tab: "reports", notice: m.reportsTakenDown },
  "tag-approve": { tab: "tags", notice: m.reviewTagApproved },
  "tag-reject": { tab: "tags", notice: m.reviewTagRejected },
  "claim-approve": { tab: "claims", notice: m.reviewClaimApproved },
  "claim-reject": { tab: "claims", notice: m.reviewClaimRejected },
} satisfies Record<string, { tab: ReviewTab; notice: () => string }>;
type Decision = keyof typeof DONE;
const isDecision = (value: string): value is Decision => Object.hasOwn(DONE, value);

export async function loadReviewQueue(context: Context) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const permissions = new Set(context.locals.session?.permissions ?? []);
  const state = readReviewState(context.url.searchParams);
  const navigation = reviewRoute.at(context.url);

  // A failed decision renders the queue again with the reason, under the API's status.
  let failure: { message: string; status: number } | null = null;
  if (context.request.method === "POST") {
    const writes = writeHeaders(context);
    if (!writes) throw new ApiError(403);
    const form = await context.request.formData();
    const action = form.get("action");
    if (typeof action !== "string" || !isDecision(action))
      return new Response(null, { status: 400 });
    try {
      await decide(action, form, writes);
      // Name the queue, so one the page chose stays open once it empties.
      return context.redirect(navigation.update({ done: action, tab: DONE[action].tab }), 303);
    } catch (caught) {
      const error = ApiError.from(caught);
      if (error.status === 401) throw error;
      failure = { message: errorMessage(error), status: error.status };
    }
  }

  // Members see the reports queue to submit to it, without a pending list.
  const readable = new Set(
    (await load(reviewQueueList({ client, headers })))
      .filter((queue) => queue.pending_path !== null)
      .map((queue) => queue.key),
  );
  const visible: ReviewTab[] = [
    ...(readable.has("builds") ? (["builds"] as const) : []),
    ...(readable.has("corrections") ? (["attention", "corrections"] as const) : []),
    ...(readable.has("reports") ? (["reports"] as const) : []),
    ...(readable.has("versions") ? (["versions"] as const) : []),
    ...(readable.has("tags") ? (["tags"] as const) : []),
    ...(permissions.has("account.claim.list") ? (["claims"] as const) : []),
  ];
  const [first] = visible;
  if (first === undefined) throw new ApiError(403);

  const address = readPageAddress(context.url.searchParams);
  // One item from each queue gives its count. Queues the API doesn't count load a page, so
  // the tab can say "20+".
  const probes = await Promise.all(
    visible.map(async (key) => {
      const page_size = key === "reports" || key === "versions" ? address.page_size : 1;
      return { key, ...(await list(key, { offset: 0, page_size })) };
    }),
  );
  const tab =
    (state.tab !== null && visible.includes(state.tab) ? state.tab : null) ??
    probes.find((probe) => probe.items.length > 0)?.key ??
    first;

  const [listing, manifest] = await Promise.all([
    list(tab, address, state.unvoted),
    tab === "attention" ? load(submissionFormCurrent({ client })) : null,
  ]);
  if (listing.items.length === 0 && address.offset > 0) throw new ApiError(404);

  const links =
    listing.total === null
      ? null
      : pageLinks(context.url, address, { ...listing, total: listing.total });
  const pagination = {
    prevHref: listing.prev && pageHref(context.url, listing.prev),
    nextHref: listing.next && pageHref(context.url, listing.next),
    pages: links?.pages,
    range: links?.range,
  };

  const done = context.url.searchParams.get("done") ?? "";
  return {
    tab,
    tabs: probes.map(({ key, total, items, next }) => ({
      key,
      count:
        total !== null
          ? m.reviewCount({ count: total })
          : next === null
            ? m.reviewCount({ count: items.length })
            : m.reviewCountMore({ count: items.length }),
      href: reviewRoute.href({ query: { tab: key } }),
    })),
    listing,
    pagination,
    unvoted: state.unvoted,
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
    notice: isDecision(done) ? DONE[done].notice() : null,
    failure,
  };

  async function list(tab: ReviewTab, address: Address, unvoted = false): Promise<ReviewListing> {
    const query = { ...address, sort: "oldest" as const };
    switch (tab) {
      case "builds": {
        return {
          tab,
          ...(await load(
            voteSessionList({
              client,
              headers,
              query: {
                ...query,
                status: ["open"],
                kind_any: ["build", "build_edit"],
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
            submissionRevisionList({ client, headers, query: { ...query, status: ["pending"] } }),
          )),
        };
      }
      case "tags": {
        return {
          tab,
          ...(await load(
            tagProposalsList({ client, headers, query: { ...query, status: "pending" } }),
          )),
        };
      }
      case "claims": {
        return { tab, ...(await load(creditClaimQueue({ client, headers, query }))) };
      }
      case "reports": {
        return {
          tab,
          ...uncounted(
            await load(
              catalogueReportList({
                client,
                headers,
                query: { offset: address.offset, limit: address.page_size + 1 },
              }),
            ),
            address,
          ),
        };
      }
      case "versions": {
        return {
          tab,
          ...uncounted(
            await load(
              reviewQueueItems({
                client,
                headers,
                path: { queue_key: "versions" },
                query: { offset: address.offset, limit: address.page_size + 1 },
              }),
            ),
            address,
          ),
        };
      }
    }
  }

  async function decide(action: Decision, form: FormData, writes: Record<string, string>) {
    const text = (name: string) => {
      const value = form.get(name);
      return typeof value === "string" ? value.trim() : "";
    };
    const id = (name: string) => {
      const value = Number(text(name));
      if (!Number.isSafeInteger(value) || value <= 0) throw new ApiError(400);
      return value;
    };
    switch (action) {
      case "report-take-down": {
        await load(
          catalogueReportTakeDown({
            client,
            headers: writes,
            path: { build_id: id("build_id") },
            body: { feedback: text("reason") === "" ? null : text("reason") },
          }),
        );
        return;
      }
      case "report-fixed":
      case "report-dismissed": {
        const body = { outcome: action === "report-fixed" ? "actioned" : "dismissed" } as const;
        if (form.has("record_id")) {
          await load(
            catalogueReportResolveRecord({
              client,
              headers: writes,
              path: { record_id: id("record_id") },
              body,
            }),
          );
          return;
        }
        const kind = BUILD_REPORT_KINDS.find((value) => value === text("kind"));
        if (kind === undefined) throw new ApiError(400);
        await load(
          catalogueReportResolve({
            client,
            headers: writes,
            path: { build_id: id("build_id"), kind },
            body,
          }),
        );
        return;
      }
      case "tag-approve":
      case "tag-reject": {
        const call = action === "tag-approve" ? tagProposalApprove : tagProposalReject;
        await load(
          call({
            client,
            headers: writes,
            path: { tag_id: id("tag_id") },
            body: { revision: id("revision") },
          }),
        );
        return;
      }
      case "claim-approve": {
        await load(
          creditClaimApprove({
            client,
            headers: writes,
            path: { claim_id: id("claim_id") },
            body: {
              credit_ids: form.getAll("credit_id").map(String),
              reassign: form.get("reassign") === "on",
            },
          }),
        );
        return;
      }
      case "claim-reject": {
        await load(
          creditClaimReject({ client, headers: writes, path: { claim_id: id("claim_id") } }),
        );
        return;
      }
    }
  }
}

/** Page a list fetched one item past the page, which says whether there is a next page. */
function uncounted<T>(items: T[], { offset, page_size }: Address): Page<T> {
  return {
    items: items.slice(0, page_size),
    total: null,
    prev: offset > 0 ? { offset: Math.max(0, offset - page_size) } : null,
    next: items.length > page_size ? { offset: offset + page_size } : null,
  };
}
