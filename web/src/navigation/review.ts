import { integer, oneOf, text } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";

/** The review queues by the tab they are under, in the order the first with work opens. Keys match the API's. */
export const REVIEW_GROUPS = {
  submissions: ["submissions"],
  reports: ["reports", "versions", "claims"],
  // Nobody waits on the last two tabs, so they never open first while a decision waits.
  cleanup: ["files", "questions", "names"],
  tags: ["tags"],
} as const;
export type ReviewGroup = keyof typeof REVIEW_GROUPS;
export type ReviewQueueKey = (typeof REVIEW_GROUPS)[ReviewGroup][number];
export const REVIEW_QUEUES: readonly ReviewQueueKey[] = Object.values(REVIEW_GROUPS).flat();

/** How many items each queue the viewer may read holds. */
export function reviewCounts(
  counts: Record<string, number> | null | undefined,
): Record<string, number> {
  const { issues, sizes, attention = 0, corrections = 0, ...rest } = counts ?? {};
  // Only their own pages count these: files and questions overlap in `issues`, and counting
  // one-off names would slow every page a moderator opens.
  return {
    ...rest,
    // Stuck drafts and build-log edits are listed with the submissions.
    ...(rest.submissions === undefined
      ? {}
      : { submissions: rest.submissions + attention + corrections }),
    ...(issues === undefined && sizes === undefined ? {} : { files: 0, questions: 0 }),
    ...(rest.tags === undefined ? {} : { names: 0 }),
  };
}

/** `view` is absent for submissions staff owe a decision or a reply. `list` saves whether the list shows. */
export const submissionQueueRoute = defineRoute("/review/submissions", {
  item: text,
  view: oneOf(["author", "decided"]),
  page: integer,
  list: oneOf(["shown", "hidden"]),
  done: text,
});

const cleanupFields = {
  page: integer,
  list: oneOf(["shown", "hidden"]),
  done: text,
  /** The last save, which can be undone while its builds are unchanged. */
  receipt: text,
  /** The draft of a new build the last save split off. */
  draft: text,
};
/** Posts whose files fit several builds, or none yet. */
export const filesRoute = defineRoute("/review/files", cleanupFields);
/** Builds whose post and facts disagree, and doors without the sizes they support. */
export const questionsRoute = defineRoute("/review/questions", cleanupFields);
/** Tag names only one build uses. */
export const namesRoute = defineRoute("/review/names", {
  page: integer,
  show: oneOf(["suggested", "other"]),
  done: text,
  failed: integer,
});
const FOCUSED = {
  submissions: submissionQueueRoute,
  files: filesRoute,
  questions: questionsRoute,
  names: namesRoute,
};

/** Queues with a page of their own. */
type FocusedQueue = keyof typeof FOCUSED;
export const isFocused = (key: string): key is FocusedQueue => Object.hasOwn(FOCUSED, key);

/** What `/review` shows: the other queues, and what was decided about catalogue issues. */
export type ReviewTab = Exclude<ReviewQueueKey, FocusedQueue> | "issues";
const REVIEW_TABS: ReviewTab[] = [
  ...REVIEW_QUEUES.filter((key) => !isFocused(key)).map((key) => key as ReviewTab),
  "issues",
];

export const reviewRoute = defineRoute("/review", {
  tab: oneOf(REVIEW_TABS),
  /** A past view of the queue; absent for its open work. */
  status: oneOf(["history", "approved", "rejected", "archived"]),
  item: integer,
  page: integer,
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
  isFocused(key) ? FOCUSED[key].href() : reviewRoute.href({ query: { tab: key } });

/** Merging two builds. Without `other`, the page asks for it. */
export const mergeReviewRoute = defineRoute("/review/merge", {
  build: integer,
  other: integer,
  /** Where a merge returns to, instead of the build that was kept. */
  from: oneOf(["questions"]),
});
