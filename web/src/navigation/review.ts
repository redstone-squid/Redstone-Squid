import { integer, oneOf, text } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";

/** The queues `/review` can show, in tab order. Keys match the API's review queues. */
export const REVIEW_TABS = [
  "builds",
  "cases",
  "attention",
  "issues",
  "corrections",
  "reports",
  "versions",
  "tags",
  "claims",
] as const;
export type ReviewTab = (typeof REVIEW_TABS)[number];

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
