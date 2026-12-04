import { Route } from "@/navigation/route";

/** The queues `/review` can show. */
const REVIEW_TABS = [
  "builds",
  "attention",
  "corrections",
  "reports",
  "versions",
  "tags",
  "claims",
] as const;
export type ReviewTab = (typeof REVIEW_TABS)[number];

export const reviewRoute = new Route<{
  tab: ReviewTab;
  unvoted: string;
  page: number;
  done: string;
}>("/review");

export type ReviewState = {
  /** Null when the URL names no queue, so the page opens the first one with work. */
  tab: ReviewTab | null;
  /** Builds only: hide sessions the viewer has voted in. */
  unvoted: boolean;
};

export function readReviewState(params: URLSearchParams): ReviewState {
  return {
    tab: REVIEW_TABS.find((tab) => tab === params.get("tab")) ?? null,
    unvoted: params.get("unvoted") === "1",
  };
}
