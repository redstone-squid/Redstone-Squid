import { integer, oneOf, text } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";

/** The review queues by the tab they are under, in the order the first with work opens. Keys match the API's. */
export const REVIEW_GROUPS = {
  submissions: ["submissions", "attention", "corrections"],
  reports: ["reports", "versions", "claims"],
  // Nobody waits on the last two, so they never open first while a decision waits.
  cleanup: ["issues", "sizes"],
  tags: ["tags"],
} as const;
export type ReviewGroup = keyof typeof REVIEW_GROUPS;
export type ReviewQueueKey = (typeof REVIEW_GROUPS)[ReviewGroup][number];
export const REVIEW_QUEUES: readonly ReviewQueueKey[] = Object.values(REVIEW_GROUPS).flat();

/** The queues `/review` shows. Submissions have a page of their own. */
export type ReviewTab = Exclude<ReviewQueueKey, "submissions">;
const REVIEW_TABS = REVIEW_QUEUES.filter((key): key is ReviewTab => key !== "submissions");

/** Work lists whose items leave once fixed, with no decisions to look back on. */
export const hasReviewHistory = (tab: ReviewTab) => tab !== "attention" && tab !== "sizes";

/** `view` is absent for submissions staff owe a decision or a reply. `list` saves whether the list shows. */
export const submissionQueueRoute = defineRoute("/review/submissions", {
  item: text,
  view: oneOf(["author", "decided"]),
  page: integer,
  list: oneOf(["shown", "hidden"]),
  done: text,
});

export const reviewRoute = defineRoute("/review", {
  tab: oneOf(REVIEW_TABS),
  /** A past view of the queue; absent for its open work. */
  status: oneOf(["history", "approved", "rejected", "archived"]),
  item: integer,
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

export const reviewQueueHref = (key: ReviewQueueKey) =>
  key === "submissions" ? submissionQueueRoute.href() : reviewRoute.href({ query: { tab: key } });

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
