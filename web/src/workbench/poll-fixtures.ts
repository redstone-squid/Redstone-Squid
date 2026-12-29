import type { Poll } from "@/features/polls/presentation";

const closed: Poll = {
  id: 1,
  kind: "generic",
  status: "closed",
  result: "cancelled",
  pass_threshold: null,
  fail_threshold: null,
  quorum: null,
  staff_review_at: null,
  awaits_staff: false,
  build_id: null,
  options: ["5×5 hipster door", "Fastest 3×3", "Something without observers"].map(
    (label, position) => ({
      id: String(position + 1),
      label,
      choice: "generic",
      multiplier: 1,
      position,
    }),
  ),
  tallies: {
    raw: { "1": 7, "2": 4 },
    weighted: { "1": 7, "2": 4 },
    upvotes: 11,
    downvotes: 0,
    net: 11,
    ballots: 11,
  },
  poll: {
    question: "Which door should we feature next?",
    visibility: "visible_live",
    scope: "network",
    deadline: "2026-01-15T18:00:00Z",
    voting_ended_at: "2026-01-15T18:00:00Z",
  },
  own_selection: null,
  voters: [
    { name: "CircuitSage", option_id: "1" },
    { name: "红石猫", option_id: "1" },
    { name: null, option_id: "2" },
  ],
};

/** An open poll the visitor voted in, one a signed-out visitor reads, and a finished one. */
export function pollScenarios(): Record<"open" | "hidden" | "closed", Poll> {
  const open = {
    status: "open",
    result: "pending",
    voters: null,
    poll: { ...closed.poll, visibility: "anonymous_live", voting_ended_at: null },
  } as const;
  return {
    open: {
      ...closed,
      ...open,
      id: 2,
      own_selection: { option_id: "2" },
      viewer: { eligible: true, weight: 1, refusal: null },
    },
    hidden: {
      ...closed,
      ...open,
      id: 3,
      tallies: null,
      poll: { ...open.poll, visibility: "anonymous_hidden" },
    },
    closed,
  };
}
