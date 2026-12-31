import { integer, oneOf, text } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";

/** The queues `/review` can show, in the order the first with work opens. Keys match the API's review queues. */
export const REVIEW_TABS = [
  "builds",
  "submissions",
  "cases",
  "attention",
  "issues",
  "corrections",
  "reports",
  "versions",
  "tags",
  "claims",
  // A long backlog, so it never opens first while a decision waits.
  "sizes",
] as const;
export type ReviewTab = (typeof REVIEW_TABS)[number];

/** Work lists whose items leave once fixed, with no decisions to look back on. */
export const hasReviewHistory = (tab: ReviewTab) =>
  tab !== "attention" && tab !== "sizes" && tab !== "submissions";

export const reviewRoute = defineRoute("/review", {
  tab: oneOf(REVIEW_TABS),
  /** A past view of the queue; absent for its open work. */
  status: oneOf(["history", "waiting", "approved", "rejected", "archived"]),
  item: integer,
  unvoted: oneOf(["1"]),
  page: integer,
  build: integer,
  done: text,
  mapped: text,
  manage: integer,
  /** The page of builds using the tag under `manage`. */
  uses_page: integer,
  /** Builds a tag decision couldn't change. */
  failed: integer,
});

export const originalFileRoute = defineRoute("/review/original", {
  build: integer,
  index: integer,
  revision: integer,
});

export type ReviewState = {
  /** Null when the URL names no queue, so the page opens the first one with work. */
  tab: ReviewTab | null;
  /** Builds only: hide sessions the viewer has voted in. */
  unvoted: boolean;
};

export function readReviewState(params: URLSearchParams): ReviewState {
  const { tab, unvoted } = reviewRoute.read(params);
  return { tab: tab ?? null, unvoted: unvoted === "1" };
}

export const mergeReviewRoute = defineRoute("/review/merge", {
  build: integer,
  other: integer,
});

export const catalogueWorkspaceRoute = defineRoute("/review/catalogue");
export const reviewGroupRoute = defineRoute("/review/groups", {
  page: integer,
  topic: text,
  receipt: text,
});
