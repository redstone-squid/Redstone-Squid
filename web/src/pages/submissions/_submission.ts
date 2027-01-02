import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import { nominatedCredits, type SubmissionFailure } from "@/features/submissions/status";
import {
  creatorGet,
  creatorSuggestionQueue,
  submissionsConverse,
  submissionsDecide,
  submissionsGet,
  voteCast,
  voteClear,
  voteSessionGet,
} from "@/generated/sdk.gen";
import type { SubmissionView } from "@/generated/types.gen";
import { submissionRecordsRoute, submissionRoute } from "@/navigation/builds";
import { loadReviewEditor } from "@/pages/drafts/_editor";
import { load } from "@/server/api";
import { PostedForm } from "@/server/posted-form";
import { requireSession, writeHeaders } from "@/server/session";

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "redirect">;

/** What a form on a submission did. */
export type SubmissionOutcome = "approve" | "reject" | "request_changes" | "converse" | "vote";

const isDecision = (value: unknown) =>
  value === "approve" || value === "reject" || value === "request_changes" ? value : null;

type Options = {
  /** The vote whose round of review to show, read-only, instead of the current one. */
  round?: number;
  /** Load what editing the build in place needs, for staff who can. */
  editing?: boolean;
  /** Where to go once a posted form has been carried out. */
  landing: (outcome: SubmissionOutcome) => string;
};

/**
 * A submission with its vote, for a page whose decision, conversation and vote forms
 * post back to it. The page fetches the records it would change from `recordsUrl` once open. A
 * form that worked redirects to its `landing`. A refused one leaves its reason in `failure`,
 * with what was entered.
 */
export async function loadSubmission(
  context: Context,
  id: string,
  { round, editing, landing }: Options,
) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const path = { submission_id: id };
  const query = round === undefined ? {} : { review_session_id: round };
  const read = () => load(submissionsGet({ client, headers, query, path }));
  let detail = await read();
  const failure: SubmissionFailure = {};
  let status = 200;
  if (context.request.method === "POST") {
    if (round !== undefined) throw new ApiError(405);
    const outcome = await answer(context, detail, failure);
    if (typeof outcome === "string") return context.redirect(landing(outcome), 303);
    status = outcome.status;
    detail = await read();
  }
  const { build } = detail;
  const editable =
    editing === true &&
    detail.can_approve === true &&
    detail.submission.kind === "new_build" &&
    build?.viewer?.edit_mode === "direct"
      ? build
      : null;
  const permissions = context.locals.session?.permissions ?? [];
  const reviewsPeople =
    permissions.includes("account.claim.list") && detail.submission.status === "pending";
  const [vote, editor, people, nominations] = await Promise.all([
    detail.vote_session_id === null
      ? null
      : load(
          voteSessionGet({ client, headers, path: { vote_session_id: detail.vote_session_id } }),
        ),
    editable && loadReviewEditor(context, headers, editable, submissionRoute({ id }).href()),
    reviewsPeople
      ? load(
          creatorSuggestionQueue({
            client,
            headers,
            query: { build_id: detail.submission.build_id, page_size: 20 },
          }),
        ).then(({ items }) => items)
      : [],
    Promise.all(
      nominatedCredits(detail.changes ?? []).map(async ({ name, accountId }) => ({
        credit: name,
        account: await load(creatorGet({ client, path: { creator_id: accountId } })),
      })),
    ),
  ]);
  return {
    detail,
    vote,
    editor,
    recordsUrl: submissionRecordsRoute({ id }).href({
      query: { review_session_id: round === undefined ? undefined : String(round) },
    }),
    nominations,
    people,
    can: {
      approve: permissions.includes("account.claim.approve"),
      reject: permissions.includes("account.claim.reject"),
    },
    failure,
    status,
    historical: round !== undefined,
  };
}

/** Carry out a posted form, or fill in `failure` and return the refusal. */
async function answer(
  context: Context,
  detail: SubmissionView,
  failure: SubmissionFailure,
): Promise<SubmissionOutcome | ApiError> {
  const client = context.locals.api;
  const writes = writeHeaders(context);
  if (!writes) throw new ApiError(403);
  const path = { submission_id: detail.submission.id };
  const form = await PostedForm.read(context.request);
  if (form.text("submission_id") !== detail.submission.id) throw new ApiError(400);
  const refusal = (caught: unknown): ApiError => {
    const error = ApiError.from(caught);
    if (error.status === 401) throw error;
    return error;
  };

  const decision = isDecision(form.data.get("decision"));
  if (decision !== null) {
    const reasons = form.data.getAll("reasons").filter((code) => typeof code === "string");
    try {
      await load(
        submissionsDecide({
          client,
          headers: writes,
          path,
          body: {
            decision,
            revision: form.integer("revision"),
            reasons: reasons.map((code) => ({ code })),
            message: form.optional("message"),
          },
        }),
      );
      return decision;
    } catch (caught) {
      const error = refusal(caught);
      failure.decision = {
        message: errorMessage(error),
        decision,
        reasons,
        text: form.text("message"),
      };
      return error;
    }
  }
  if (form.text("action") === "converse") {
    const kind = form.text("kind") === "note" ? "note" : "message";
    const signed = form.text("signed") === "true";
    const field = form.optional("field");
    try {
      await load(
        submissionsConverse({
          client,
          headers: writes,
          path,
          body: {
            kind,
            body: form.text("body"),
            field,
            signed_as_staff: kind === "message" && signed,
          },
        }),
      );
      return "converse";
    } catch (caught) {
      const error = refusal(caught);
      failure.conversation = {
        message: errorMessage(error),
        kind,
        signed,
        text: form.text("body"),
        field: field ?? "",
      };
      return error;
    }
  }
  if (detail.vote_session_id === null || form.id("vote_session_id") !== detail.vote_session_id)
    throw new ApiError(409);
  const vote = { vote_session_id: detail.vote_session_id };
  const option = form.data.get("option");
  if (typeof option !== "string") throw new ApiError(400);
  if (option !== "")
    await load(voteCast({ client, headers: writes, path: vote, body: { option_ids: [option] } }));
  else await load(voteClear({ client, headers: writes, path: vote }));
  return "vote";
}
