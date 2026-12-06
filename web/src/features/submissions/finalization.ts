import { buildRoute, submissionRoute } from "@/navigation/builds";
import type {
  DraftEditResult,
  DraftPreparationResponse,
  SubmissionAttemptResponse,
} from "@/generated/types.gen";

/** What starting or reading a draft's finalization returns. */
export type FinalizationOutcome =
  SubmissionAttemptResponse | DraftPreparationResponse | DraftEditResult;

/**
 * The localized path a finished finalization leads to: the submission under review, or the
 * build an edit published to. Null while it is still running or stopped on issues.
 */
export function finalizedPath(outcome: FinalizationOutcome): string | null {
  if ("submission_id" in outcome && outcome.submission_id != null)
    return submissionRoute({ id: outcome.submission_id }).href();
  if ("review_vote_id" in outcome) return buildRoute({ id: outcome.build_id }).href();
  if ("attempt_id" in outcome && outcome.build_id != null)
    return buildRoute({ id: outcome.build_id }).href();
  return null;
}
