import * as m from "@/locales/messages.gen";
import type {
  DraftMediaListResponse,
  DraftSchematicResponse,
  PreviewRecord,
  RecordPreview,
  SubmissionDetail,
  VoteSessionDetail,
} from "@/generated/types.gen";

const facts = () => ({
  title: m.storyCopperBolt55(),
  dimensions: { width: 9, height: 7, depth: 4 },
  creators: ["CircuitSage", "红石猫"],
  opening_time: 8,
});

function submission(
  overrides: Partial<SubmissionDetail["submission"]> = {},
  detail: Partial<SubmissionDetail> = {},
): SubmissionDetail {
  return {
    submission: {
      id: "story-submission",
      build_id: 1,
      title: m.storyCopperBolt55(),
      kind: "new_build",
      status: "pending",
      submitted_at: "2026-01-12T00:00:00Z",
      published: false,
      decided_revision: null,
      ...overrides,
    },
    base_revision: null,
    vote_session_id: null,
    facts: facts(),
    review_revision: null,
    reviewed_facts: {},
    ...detail,
  };
}

function vote(overrides: Partial<VoteSessionDetail> = {}): VoteSessionDetail {
  return {
    id: 1,
    kind: "build",
    status: "open",
    result: "pending",
    pass_threshold: 3,
    fail_threshold: -3,
    build_id: 1,
    options: [
      { id: "up", label: null, choice: "up", multiplier: 1, position: 0 },
      { id: "down", label: null, choice: "down", multiplier: -1, position: 1 },
    ],
    tallies: {
      raw: { up: 2, down: 1 },
      weighted: { up: 2, down: 1 },
      upvotes: 2,
      downvotes: 1,
      net: 1,
    },
    poll: null,
    own_selection: null,
    voters: null,
    viewer: { eligible: true, weight: 1 },
    ...overrides,
  };
}

/** A submission as each kind of visitor sees it, with the review vote it links to, if any. */
export function submissionScenarios() {
  return {
    reviewer: {
      detail: submission(
        {},
        { vote_session_id: 1, review_revision: 2, can_approve: true, can_reject: true },
      ),
      vote: vote(),
    },
    voted: {
      detail: submission({ kind: "edit" }, { vote_session_id: 1 }),
      vote: vote({ own_selection: { option_id: "up" } }),
    },
    submitter: { detail: submission(), vote: null },
    published: {
      detail: submission(
        { status: "approved", published: true, decided_revision: 2 },
        { review_revision: 2, reviewed_facts: { ...facts(), opening_time: 9 } },
      ),
      vote: null,
    },
    rejected: {
      detail: submission({ status: "rejected" }, { feedback: m.storyAFastFlush55Door() }),
      vote: null,
    },
  };
}

function previewed(
  title: string,
  outcome: PreviewRecord["outcome"],
  overrides: Partial<PreviewRecord> = {},
): PreviewRecord {
  return {
    record_id: null,
    category_key: title,
    edition: "Java",
    catalogue_name: { formal: { first_line: title, second_line: null }, inline: title },
    criterion: "fastest",
    release: null,
    version_id: null,
    outcome,
    missing: [],
    current_holders: [
      {
        build_id: 2,
        catalogue_name: {
          formal: { first_line: m.storyObserverlessIris(), second_line: null },
          inline: m.storyObserverlessIris(),
        },
        author_name: null,
        deltas: [],
      },
    ],
    ...overrides,
  };
}

/** What a submission would do to the records: every outcome, and facts still unknown. */
export function previewScenarios(): Record<"outcomes" | "missingFacts", RecordPreview> {
  const evaluated_at = "2026-01-12T09:30:00Z";
  return {
    outcomes: {
      revision: 2,
      evaluated_at,
      missing_fields: [],
      records: [
        previewed(m.storyFastestFlushDoor(), "holds", {
          current_holders: [
            {
              build_id: 2,
              catalogue_name: {
                formal: { first_line: m.storyObserverlessIris(), second_line: null },
                inline: m.storyObserverlessIris(),
              },
              author_name: null,
              deltas: [
                {
                  metric: "opening_time",
                  unit: "game_ticks",
                  candidate: 8,
                  holder: 12,
                  difference: -4,
                },
              ],
            },
          ],
        }),
        previewed(m.storySmallestIris(), "shares", { version_id: 7, release: "Java 1.21.7" }),
        previewed(m.storySlimExtender(), "ties_later"),
        previewed(m.storyCopperBolt55(), "loses", {
          current_holders: [
            {
              build_id: 2,
              catalogue_name: null,
              author_name: null,
              deltas: [
                { metric: "volume", unit: "blocks", candidate: 252, holder: 180, difference: 72 },
              ],
            },
          ],
        }),
      ],
    },
    missingFacts: {
      revision: null,
      evaluated_at,
      missing_fields: ["opening_time", "dimensions"],
      records: [
        previewed(m.storyFastestFlushDoor(), "undecided", {
          missing: [
            { fact: "opening", fields: ["opening_time"], build_id: null },
            { fact: "completion_at", fields: ["completion_date"], build_id: 2 },
          ],
        }),
      ],
    },
  };
}

/** A draft's uploads: none yet, and a ready schematic beside media still processing. */
export function draftAttachmentScenarios(): Record<
  "empty" | "uploaded",
  { schematics: DraftSchematicResponse[]; media: DraftMediaListResponse }
> {
  const limits = {
    max_upload_bytes: 50_000_000,
    max_images: 8,
    max_videos: 2,
    max_output_bytes: 50_000_000,
  };
  return {
    empty: { schematics: [], media: { media: [], limits } },
    uploaded: {
      schematics: [
        {
          id: "door",
          filename: "copper-bolt.schem",
          sha256: null,
          byte_size: 2048,
          state: "ready",
        },
      ],
      media: {
        limits,
        media: [
          {
            id: "front",
            draft_id: "story-draft",
            kind: "image",
            status: "processing",
            source_content_type: "image/png",
            artifacts: [],
          },
        ],
      },
    },
  };
}
