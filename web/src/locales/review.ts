import type { ReviewReason, VoteSessionResult } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

export const voteResultLabel = (result: VoteSessionResult) =>
  ({
    approved: m.creatorClaimApproved,
    denied: m.creatorClaimRejected,
    cancelled: m.submissionCancelled,
    pending: m.creatorClaimPending,
  })[result]();

/** What an open submission waits for. */
export const reviewReasonLabel = (reason: ReviewReason) =>
  ({
    reply: m.reviewReasonReply,
    vote: m.reviewReasonVote,
    decision: m.reviewReasonDecision,
    unapplied: m.reviewReasonUnapplied,
  })[reason]();

const STATUSES = {
  approved: { label: m.creatorClaimApproved, tone: "success" },
  rejected: { label: m.creatorClaimRejected, tone: "danger" },
  cancelled: { label: m.submissionCancelled, tone: "info" },
  stale: { label: m.submissionReviewStale, tone: "warning" },
  pending: { label: m.creatorClaimPending, tone: "info" },
  changes_requested: { label: m.submissionChangesRequested, tone: "warning" },
} as const;

const status = (value: string) =>
  Object.hasOwn(STATUSES, value) ? STATUSES[value as keyof typeof STATUSES] : STATUSES.pending;

export const statusLabel = (value: string): string => status(value).label();

/** The `Notice` tone for a submission status. */
export const statusTone = (value: string) => status(value).tone;
