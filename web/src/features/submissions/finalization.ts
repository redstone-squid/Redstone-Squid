import type {
  DraftEditResult,
  DraftPreparationResponse,
  SubmissionAttemptResponse,
} from "@/generated/types.gen";

/** What starting or reading a draft's finalization returns. */
export type FinalizationOutcome =
  SubmissionAttemptResponse | DraftPreparationResponse | DraftEditResult;

/**
 * The unprefixed path a finished finalization leads to: the submission under review, or the
 * build an edit published to. Null while it is still running or stopped on issues.
 */
export function finalizedPath(outcome: FinalizationOutcome): string | null {
  if ("submission_id" in outcome && outcome.submission_id != null)
    return `/submissions/${outcome.submission_id}`;
  if ("review_vote_id" in outcome) return `/builds/${outcome.build_id}`;
  if ("attempt_id" in outcome && outcome.build_id != null) return `/builds/${outcome.build_id}`;
  return null;
}
