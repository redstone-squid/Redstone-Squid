import type {
  CreditClaimReview,
  RecalculationProposalResponse,
  ReportGroupView,
  ReviewedNameView,
  ReviewItem,
  ReviewRecord,
  TagProposalDetail,
} from "@/generated/types.gen";
import * as m from "@/locales/messages-workbench.gen";
import { buildScenarios } from "./fixtures";

const created_at = "2026-01-12T00:00:00Z";
const member = { account_id: "00000000-0000-4000-8000-000000000001", name: "CircuitSage" };
const moderator = { account_id: "00000000-0000-4000-8000-000000000002", name: "PistonPioneer" };

const proposal = (
  id: number,
  name: string,
  overrides: Partial<TagProposalDetail> = {},
): TagProposalDetail => ({
  id,
  revision: 1,
  edition: null,
  name,
  description: m.storyAFastFlush55Door(),
  query_name: null,
  value_type: "none",
  status: "approved",
  created_at,
  proposer: member,
  ...overrides,
});

/** One waiting item or more for each review queue, as staff see them. */
export function reviewFixtures() {
  const { standard, crowded, noPreview, expandable } = buildScenarios();
  const item = (id: string, overrides: Partial<ReviewItem>): ReviewItem => ({
    id,
    subject: "build",
    subject_id: "1",
    build: standard,
    ...overrides,
  });
  const credit = (id: number, owner: typeof member | null) => ({
    credit_id: `c${String(id)}`,
    build_id: id,
    catalogue_name: (id === 1 ? standard : crowded).catalogue_name,
    given_name: null,
    owner,
  });
  const correction = {
    id: "correction",
    run_id: "run",
    source_message_id: "1",
    source_content: null,
    source_link: null,
    linked_builds: [standard],
    build: standard,
    spec: {},
    build_id: standard.id,
    expected_revision: 1,
    before: {},
    after: {},
    status: "pending",
    created_at,
    applied_at: null,
    expires_at: "2099-01-12T00:00:00Z",
    applied_revision: null,
  } satisfies RecalculationProposalResponse;
  const rows = [
    { label: m.storyOpeningTime(), before: "20 gt", after: "18 gt", kind: "changed" as const },
  ];
  const report = { category: null, created_at, reporter: member.name };
  return {
    claims: [
      {
        id: 9,
        name: "RedFox",
        created_at,
        claimant: member,
        claimant_identities: [
          {
            provider: "discord",
            subject: "1",
            display_name: "circuitsage",
            verified_at: created_at,
          },
          { provider: "java", subject: "2", display_name: "RedFox", verified_at: created_at },
        ],
        credits: [credit(1, null), credit(2, moderator)],
      },
    ] satisfies CreditClaimReview[],
    corrections: [
      { ...correction, rows },
      {
        ...correction,
        id: "applied",
        rows,
        status: "applied",
        applied_at: "2026-01-14T00:00:00Z",
        applied_revision: 2,
      },
    ] satisfies (RecalculationProposalResponse & { rows: typeof rows })[],
    sizes: [
      item("sizes", {
        build: { ...expandable, scaling: null },
        needs: ["tile", "opening", "volume", "limits"],
      }),
    ],
    versions: [item("versions", { description: "Java 1.21.4" })],
    submissions: (["decision", "reply"] as const).map((reason, index) => ({
      ...item(reason, { subject: "submission" }),
      href: "#submissionqueue",
      submission: {
        reason,
        submission: {
          id: reason,
          build_id: standard.id,
          title: null,
          kind: index === 0 ? ("new_build" as const) : ("edit" as const),
          status: "pending" as const,
          submitted_at: created_at,
          published: index === 1,
          decided_revision: null,
        },
      },
    })),
    reports: [
      {
        build: standard,
        record: null,
        kind: "wrong_category",
        reports: [
          { ...report, id: 1, kind: "wrong_category", category: "entrance", note: null },
          {
            ...report,
            id: 2,
            kind: "wrong_category",
            note: "It opens from one side.",
            reporter: null,
          },
        ],
      },
      {
        build: null,
        record: {
          record_id: 901,
          catalogue_name: noPreview.catalogue_name,
          edition: "Java",
          holder_builds: [noPreview],
        },
        kind: "better_build",
        reports: [
          { ...report, id: 3, kind: "better_build", note: "A 4-tick version on my server" },
        ],
      },
    ] satisfies ReportGroupView[],
    names: [
      {
        kind: "restriction",
        name: "Fully-seamless",
        builds: 2,
        examples: [standard],
        proposal: null,
      },
      {
        kind: "showcase",
        name: m.storyUnofficialTag(),
        builds: 1,
        examples: [crowded],
        proposal: proposal(5, m.storyUnofficialTag(), { status: "pending" }),
      },
    ] satisfies ReviewedNameView[],
    choices: {
      restriction: [
        { key: "full_seamless", name: m.storyFullSeamless(), aliases: ["fully seamless"] },
        { key: "no_observers", name: m.storyNoObservers(), aliases: [] },
      ],
      pattern: [],
      showcase: [],
    },
    management: {
      tags: [proposal(6, m.storySeamless()), proposal(7, m.storyUnofficialTag())],
      current: proposal(7, m.storyUnofficialTag()),
      uses: [
        { build_id: 1, definition_revision: 1, inherited_from: null, added_at: created_at },
        { build_id: 2, definition_revision: null, inherited_from: 1, added_at: created_at },
      ],
      total: 2,
      previous: null,
      next: null,
    },
    history: [
      {
        id: 1,
        outcome: "approved",
        occurred_at: "2026-01-14T00:00:00Z",
        reviewer: moderator,
        subject: "RedFox",
        participant: member.name,
        accepted: [1, 2],
        declined: [3],
      },
      {
        id: 2,
        outcome: "rejected",
        occurred_at: "2026-01-13T00:00:00Z",
        reviewer: moderator,
        subject: "TorchTinkerer",
        declined: [2],
        note: "The video names someone else.",
      },
    ] satisfies ReviewRecord[],
  };
}
