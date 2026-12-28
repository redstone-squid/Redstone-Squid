import type {
  CreditClaimDetail,
  InboxNotificationDetail,
  NotificationSubscriptionDetail,
  PublicAccountDetail,
  SubmissionSummary,
} from "@/generated/types.gen";
import * as m from "@/locales/messages-workbench.gen";
import { buildFixtures, recordFixtures } from "./fixtures";

const created_at = "2026-01-12T00:00:00Z";

/** Unread and read news: a record gained, a refused build with a reason, and a settled claim. */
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
      payload: { kind: "claim_resolved", name: "CircuitSage", approved: 1, total: 2 },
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

/** A claim on two credits, waiting and then partly approved. */
export function claimFixtures(): Record<"pending" | "approved", CreditClaimDetail> {
  const pending: CreditClaimDetail = {
    id: 1,
    name: "CircuitSage",
    created_at,
    resolved_at: null,
    status: "pending",
    credits: [
      { credit_id: "c1", build_id: 1 },
      { credit_id: "c2", build_id: 2 },
    ],
    approved_credit_ids: [],
  };
  return {
    pending,
    approved: {
      ...pending,
      id: 2,
      status: "approved",
      resolved_at: "2026-01-14T00:00:00Z",
      approved_credit_ids: ["c1"],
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

export const nominationFixtures = (): { credit: string; account: PublicAccountDetail }[] => [
  {
    credit: "Circuit",
    account: {
      id: "00000000-0000-4000-8000-000000000001",
      hidden: false,
      name: "CircuitSage",
    },
  },
];
