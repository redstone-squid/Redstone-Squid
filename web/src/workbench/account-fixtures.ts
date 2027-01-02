import type {
  CreatorRef,
  CreatorSuggestionDetail,
  InboxNotificationDetail,
  NotificationSubscriptionDetail,
  PublicCreatorDetail,
  SubmissionSummary,
} from "@/generated/types.gen";
import * as m from "@/locales/messages-workbench.gen";
import { buildFixtures, recordFixtures } from "./fixtures";

const created_at = "2026-01-12T00:00:00Z";

/** Unread and read news: a record gained, a refused build with a reason, and a settled suggestion. */
export function notificationFixtures(): InboxNotificationDetail[] {
  const [copper] = buildFixtures();
  const [fastest] = recordFixtures();
  const build = {
    id: 1,
    catalogue_name: copper?.catalogue_name ?? null,
    status: "approved" as const,
    given_name: null,
  };
  const item = { revision: 1, created_at, read_at: null, href: "#notificationlist" };
  return [
    {
      ...item,
      id: 1,
      payload: {
        kind: "record_gained",
        build,
        records: [
          { id: 901, catalogue_name: fastest?.catalogue_name ?? null, historical_label: null },
        ],
      },
    },
    {
      ...item,
      id: 2,
      payload: {
        kind: "build_denied",
        build,
        entry: {
          event: "rejected",
          author: "PistonPioneer",
          body: m.storyEvidenceVideoMissing(),
          reasons: [],
        },
      },
    },
    {
      ...item,
      id: 3,
      read_at: created_at,
      payload: { kind: "suggestion_resolved", name: "CircuitSage", approved: 1, total: 2 },
    },
  ];
}

/** One follow of each kind. */
export function followFixtures(): (NotificationSubscriptionDetail & { href: string | null })[] {
  const follow = {
    creator_id: null,
    record_id: null,
    record_scope: null,
    filter: null,
    subject_label: null,
    subject_href: null,
    filter_summary: null,
    href: "#followlist",
  };
  return [
    { ...follow, id: 1, kind: "creator", subject_label: "CircuitSage" },
    { ...follow, id: 2, kind: "record", subject_label: m.storyFastestFlushDoor() },
    { ...follow, id: 3, kind: "record_filter", filter: {}, filter_summary: m.storyDoorBuilds() },
    { ...follow, id: 4, kind: "build_search", search_query: "flush 5x5", href: null },
  ];
}

const person = (id: number, name: string, ref: Partial<CreatorRef> = {}): CreatorRef => ({
  id: `00000000-0000-4000-8000-00000000000${String(id)}`,
  name,
  avatar_url: null,
  claimed: false,
  provisional: false,
  build_count: 2,
  ...ref,
});

/**
 * Suggestions about people: someone new with two accounts and two builds, the same once partly
 * approved, and two pages that may be one person.
 */
export function suggestionFixtures(): Record<
  "pending" | "approved" | "merge",
  CreatorSuggestionDetail
> {
  const [first, second] = buildFixtures();
  const pending: CreatorSuggestionDetail = {
    id: 1,
    status: "pending",
    created_at,
    resolved_at: null,
    undone_at: null,
    subject: "CircuitSage",
    creator: person(1, "CircuitSage", { provisional: true, build_count: 0 }),
    merge: null,
    display_name: "CircuitSage",
    handles: [
      {
        handle: {
          platform: "youtube",
          value: "@circuitsage",
          url: "https://www.youtube.com/@circuitsage",
        },
        decision: null,
        matches: [],
      },
      {
        handle: { platform: "discord", value: "circuitsage" },
        decision: null,
        matches: [person(2, "Circuit")],
      },
    ],
    removed_handles: [],
    credits: [first, second].map((build, index) => ({
      credit_id: `c${String(index)}`,
      build_id: build?.id ?? index,
      credited_as: "CircuitSage",
      catalogue_name: build?.catalogue_name ?? null,
      given_name: null,
      owner: index === 0 ? null : person(2, "Circuit"),
    })),
    approved_credit_ids: [],
    source: "https://www.youtube.com/@circuitsage/about",
    build_id: null,
    suggested_by: { account_id: person(3, "RedFox").id, name: "RedFox" },
    resolved_by: null,
    evidence: [{ platform: "discord", value: "redfox", verified: true }],
    from_link: false,
    decide_after: null,
  };
  return {
    pending,
    approved: {
      ...pending,
      id: 2,
      status: "approved",
      resolved_at: "2026-01-14T00:00:00Z",
      approved_credit_ids: ["c0"],
      handles: pending.handles.map((row, index) => ({
        ...row,
        decision: index === 0 ? "public" : "rejected",
      })),
    },
    merge: {
      ...pending,
      id: 3,
      subject: "RedFox",
      creator: person(3, "RedFox", { claimed: true }),
      merge: person(4, "Red_Fox"),
      display_name: null,
      handles: [],
      credits: [],
      evidence: [],
    },
  };
}

/** Submissions in the states their submitter sees, one of them an edit. */
export function submissionSummaries(): SubmissionSummary[] {
  const summary = {
    build_id: 1,
    title: m.storyCopperBolt55(),
    kind: "new_build",
    submitted_at: created_at,
    published: false,
    decided_revision: null,
  } satisfies Partial<SubmissionSummary>;
  return [
    { ...summary, id: "pending", status: "pending" },
    { ...summary, id: "changes", status: "changes_requested", title: m.storyObserverlessIris() },
    { ...summary, id: "approved", status: "approved", kind: "edit", published: true },
  ];
}

export const nominationFixtures = (): { credit: string; account: PublicCreatorDetail }[] => [
  {
    credit: "Circuit",
    account: {
      id: "00000000-0000-4000-8000-000000000001",
      hidden: false,
      name: "CircuitSage",
      was_redirected: false,
    },
  },
];
