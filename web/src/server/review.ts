import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import { readReviewState, REVIEW_TABS, reviewRoute, type ReviewTab } from "@/navigation/review";
import {
  catalogueIssue,
  catalogueIssueDecide,
  catalogueReportList,
  catalogueReportResolve,
  catalogueReportResolveRecord,
  catalogueReportTakeDown,
  creditClaimApprove,
  creditClaimQueue,
  creditClaimReject,
  reviewQueueHistory,
  reviewQueueItems,
  submissionCorrectionInbox,
  submissionFormCurrent,
  submissionRevisionList,
  communityTagRevise,
  communityTagUses,
  tagProposalsList,
  tagProposalReject,
  tagReviewReassign,
  tagReviewApprove,
  tagReviewDrop,
  tagReviewList,
  tagReviewMap,
  voteSessionList,
} from "@/generated/sdk.gen";
import type {
  CatalogueIssue,
  CreditClaimReview,
  DraftSummaryResponse,
  PageAnchor,
  RecalculationProposalResponse,
  ReportGroupView,
  ReportKind,
  ReviewRecord,
  ReviewItem,
  ReviewedNameView,
  ReviewVoteSummary,
  TagProposalDetail,
  TagSummary,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { load } from "./api";
import { loadEveryPage, pageHref, pageLinks, readPageAddress } from "./pagination";
import { PostedForm } from "./posted-form";
import { requireSession, writeHeaders } from "./session";
import { allTags } from "./tags";

/**
 * Loading for `/review`, every queue waiting on staff, one tab each. The loader answers the
 * page's decision forms with a redirect back to the same tab and page, or returns what the
 * page renders. Islands send the same forms with `Accept: application/json` to decide in
 * place: they get 204, or the failure's message as JSON, and never a page.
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

// Kinds whose reports name a build; better-build reports name a record and post `record_id`.
const BUILD_REPORT_KINDS: readonly ReportKind[] = ["incorrect_data", "wrong_category", "invalid"];

/** Confirmations for the `done` query a decision redirects with. */
const DONE = {
  measurements: { tab: "issues", notice: m.issueSaved },
  resolve: { tab: "issues", notice: m.issueSaved },
  exclude: { tab: "issues", notice: m.issueSaved },
  assign: { tab: "issues", notice: m.issueSaved },
  "report-fixed": { tab: "reports", notice: m.reportsFixedDone },
  "report-dismissed": { tab: "reports", notice: m.reportsDismissedDone },
  "report-take-down": { tab: "reports", notice: m.reportsTakenDown },
  "tag-define": { tab: "tags", notice: m.reviewTagDefined },
  "tag-reassign": { tab: "tags", notice: m.reviewTagReassigned },
  "tag-approve": { tab: "tags", notice: m.reviewTagApproved },
  "tag-map": { tab: "tags", notice: m.reviewTagMapped },
  "measurement-reject": { tab: "tags", notice: m.reviewTagDropped },
  "tag-drop": { tab: "tags", notice: m.reviewTagDropped },
  "claim-approve": { tab: "claims", notice: m.reviewClaimApproved },
  "claim-reject": { tab: "claims", notice: m.reviewClaimRejected },
} satisfies Record<string, { tab: ReviewTab; notice: () => string }>;
type Decision = keyof typeof DONE;
const isDecision = (value: string): value is Decision => Object.hasOwn(DONE, value);
const TAG_KINDS = [
  "restriction",
  "pattern",
  "showcase",
] as const satisfies ReviewedNameView["kind"][];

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
  let failure: { message: string; status: number } | null = null;
  if (context.request.method === "POST") {
    const writes = writeHeaders(context);
    if (!writes) throw new ApiError(403);
    const form = await PostedForm.read(context.request);
    const action = form.text("action");
    if (!isDecision(action)) return new Response(null, { status: 400 });
    const inPlace = context.request.headers.get("Accept") === "application/json";
    try {
      const failed = await decide(action, form, writes);
      if (action === "assign" && failed > 0) {
        if (inPlace) return new Response(null, { status: 202 });
        return context.redirect(
          navigation.update({ tab: "issues", done: "processing", mapped: null, failed: null }),
          303,
        );
      }
      if (inPlace) {
        // The name stays queued while some of its builds still hold it.
        return failed > 0
          ? Response.json({ message: m.reviewTagFailed({ count: failed }) }, { status: 409 })
          : new Response(null, { status: 204 });
      }
      // Name the queue, so one the page chose stays open once it empties.
      return context.redirect(
        navigation.update({
          done: action,
          mapped: action === "tag-map" ? form.optional("tag_key") : null,
          tab: DONE[action].tab,
          failed: failed > 0 ? failed : null,
        }),
        303,
      );
    } catch (caught) {
      const error = ApiError.from(caught);
      if (error.status === 401) throw error;
      if (inPlace) return Response.json({ message: errorMessage(error) }, { status: error.status });
      failure = { message: errorMessage(error), status: error.status };
    }
  }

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
    list(tab, address, !history && state.unvoted),
    tab === "attention" ? load(submissionFormCurrent({ client })) : null,
    !history && tab === "tags" ? tagChoices() : null,
    !history && tab === "tags" && manage !== undefined ? communityManagement(manage) : null,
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
          : isDecision(done)
            ? DONE[done].notice()
            : null,
    unchanged: failed > 0 ? m.reviewTagFailed({ count: failed }) : null,
    failure,
    tagChoices: choices,
    management,
    canReassign: permissions.has("tag.proposal.archive"),
  };

  async function communityManagement(id: number) {
    async function definitions(status: "approved" | "archived") {
      const tags = await loadEveryPage((cursor) =>
        load(tagProposalsList({ client, headers, query: { status, cursor, page_size: 50 } })),
      );
      return tags.filter((item) => item.value_type === "none");
    }
    const [active, archived] = await Promise.all([
      definitions("approved"),
      definitions("archived"),
    ]);
    const tags = [...active, ...archived];
    const current = tags.find((tag) => tag.id === id);
    const uses = current
      ? await load(communityTagUses({ client, headers, path: { tag_id: id } }))
      : [];
    const size = 25;
    const batch = Math.max(
      0,
      Math.min(reviewRoute.read(context.url).batch ?? 0, Math.ceil(uses.length / size) - 1),
    );
    return {
      tags,
      current,
      uses: uses.slice(batch * size, (batch + 1) * size),
      total: uses.length,
      previous: batch > 0 ? navigation.update({ batch: batch - 1, done: null }) : null,
      next:
        (batch + 1) * size < uses.length
          ? navigation.update({ batch: batch + 1, done: null })
          : null,
    };
  }

  /** Approved tags each kind of name can map to; restrictions and patterns take official ones. */
  async function tagChoices() {
    const entries = await Promise.all(
      TAG_KINDS.map(async (kind) => {
        const tags = await allTags(context, {
          kind,
          sort: "display",
          ...(kind === "showcase" ? {} : { authority: "official" as const }),
        });
        return [
          kind,
          tags
            .filter((tag) => kind !== "showcase" || tag.value_type === "none")
            .map(({ key, name, aliases }) => ({ key, name, aliases })),
        ] as const;
      }),
    );
    return Object.fromEntries(entries) as Record<
      ReviewedNameView["kind"],
      Pick<TagSummary, "key" | "name" | "aliases">[]
    >;
  }

  async function list(tab: ReviewTab, address: Address, unvoted = false): Promise<ReviewListing> {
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

  /** Make the decision; returns how many builds it couldn't change. */
  async function decide(
    action: Decision,
    form: PostedForm,
    writes: Record<string, string>,
  ): Promise<number> {
    switch (action) {
      case "assign":
      case "resolve":
      case "exclude":
      case "measurements": {
        const result = await load(
          catalogueIssueDecide({
            client,
            headers: writes,
            path: { build_id: form.id("build_id") },
            body: {
              decision: action,
              revision: Number(form.text("revision")),
              index: Number(form.text("index")),
              reason: form.text("reason"),
              ...(action === "measurements"
                ? {
                    width: form.id("width"),
                    height: form.id("height"),
                    depth: form.id("depth"),
                    reported: form.text("reported") !== "" ? form.id("reported") : null,
                  }
                : {}),
            },
          }),
        );
        return result.saved ? 0 : 1;
      }
      case "report-take-down": {
        await load(
          catalogueReportTakeDown({
            client,
            headers: writes,
            path: { build_id: form.id("build_id") },
            body: { message: form.optional("reason") },
          }),
        );
        return 0;
      }
      case "report-fixed":
      case "report-dismissed": {
        const body = { outcome: action === "report-fixed" ? "actioned" : "dismissed" } as const;
        if (form.data.has("record_id")) {
          await load(
            catalogueReportResolveRecord({
              client,
              headers: writes,
              path: { record_id: form.id("record_id") },
              body,
            }),
          );
          return 0;
        }
        const kind = BUILD_REPORT_KINDS.find((value) => value === form.text("kind"));
        if (kind === undefined) throw new ApiError(400);
        await load(
          catalogueReportResolve({
            client,
            headers: writes,
            path: { build_id: form.id("build_id"), kind },
            body,
          }),
        );
        return 0;
      }
      case "tag-define": {
        await load(
          communityTagRevise({
            client,
            headers: writes,
            path: { tag_id: form.id("tag_id") },
            body: {
              revision: form.id("revision"),
              name: form.text("name"),
              description: form.text("description"),
            },
          }),
        );
        return 0;
      }
      case "tag-reassign": {
        const choices = form.data.getAll("build_id").flatMap((key) => {
          if (typeof key !== "string") throw new ApiError(400);
          const build_id = Number(key);
          const tags = form.data.getAll(`targets-${key}`).map(Number);
          if (form.data.has(`remove-${key}`) && tags.length > 0) throw new ApiError(400);
          return tags.length > 0 || form.data.has(`remove-${key}`) ? [{ build_id, tags }] : [];
        });
        await load(
          tagReviewReassign({
            client,
            headers: writes,
            query: { tag_id: form.id("tag_id") },
            body: {
              revision: form.id("revision"),
              merge_into: form.text("merge_into") !== "" ? form.id("merge_into") : null,
              choices,
            },
          }),
        );
        return 0;
      }
      case "measurement-reject": {
        await load(
          tagProposalReject({
            client,
            headers: writes,
            path: { tag_id: form.id("tag_id") },
            body: { revision: form.id("revision") },
          }),
        );
        return 0;
      }
      case "tag-approve": {
        const proposal =
          form.text("tag_id") !== ""
            ? { id: form.id("tag_id"), revision: form.id("revision") }
            : null;
        const result = await load(
          tagReviewApprove({
            client,
            headers: writes,
            body: { name: form.text("name"), proposal },
          }),
        );
        return result.failed.length;
      }
      case "tag-map":
      case "tag-drop": {
        const kind = TAG_KINDS.find((value) => value === form.text("kind"));
        if (kind === undefined) throw new ApiError(400);
        const result =
          action === "tag-map"
            ? await load(
                tagReviewMap({
                  client,
                  headers: writes,
                  body: { kind, name: form.text("name"), tag_key: form.text("tag_key") },
                }),
              )
            : await load(
                tagReviewDrop({ client, headers: writes, body: { kind, name: form.text("name") } }),
              );
        return result.failed.length;
      }
      case "claim-approve": {
        await load(
          creditClaimApprove({
            client,
            headers: writes,
            path: { claim_id: form.id("claim_id") },
            body: {
              credit_ids: form.data.getAll("credit_id").map(String),
              reassign: form.checked("reassign"),
            },
          }),
        );
        return 0;
      }
      case "claim-reject": {
        await load(
          creditClaimReject({ client, headers: writes, path: { claim_id: form.id("claim_id") } }),
        );
        return 0;
      }
    }
  }
}
