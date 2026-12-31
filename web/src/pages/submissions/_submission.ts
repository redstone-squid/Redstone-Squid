import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import { corrections } from "@/features/catalogue/review/corrections";
import { nominatedCredits, type SubmissionFailure } from "@/features/submissions/status";
import {
  accountPublicGet,
  buildsUpdate,
  submissionsConverse,
  submissionsDecide,
  submissionsGet,
  voteCast,
  voteClear,
  voteSessionGet,
} from "@/generated/sdk.gen";
import type { SubmissionView } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { submissionRecordsRoute } from "@/navigation/builds";
import { load } from "@/server/api";
import { PostedForm } from "@/server/posted-form";
import { requireSession, writeHeaders } from "@/server/session";

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "redirect">;

/** What a form on a submission did. */
export type SubmissionOutcome =
  "approve" | "reject" | "request_changes" | "correct" | "converse" | "vote";

const isDecision = (value: unknown) =>
  value === "approve" || value === "reject" || value === "request_changes" ? value : null;

type Options = {
  /** The vote whose round of review to show, read-only, instead of the current one. */
  round?: number;
  /** Where to go once a posted form has been carried out. */
  landing: (outcome: SubmissionOutcome) => string;
};

/**
 * A submission with its vote, for a page whose decision, correction, conversation and vote forms
 * post back to it. The page fetches the records it would change from `recordsUrl` once open. A
 * form that worked redirects to its `landing`. A refused one leaves its reason in `failure`,
 * with what was entered.
 */
export async function loadSubmission(context: Context, id: string, { round, landing }: Options) {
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
    // A correction can be saved before its approval is refused.
    detail = await read();
  }
  const [vote, nominations] = await Promise.all([
    detail.vote_session_id === null
      ? null
      : load(
          voteSessionGet({ client, headers, path: { vote_session_id: detail.vote_session_id } }),
        ),
    Promise.all(
      nominatedCredits(detail.changes ?? []).map(async ({ name, accountId }) => ({
        credit: name,
        account: await load(accountPublicGet({ client, path: { account_id: accountId } })),
      })),
    ),
  ]);
  return {
    detail,
    vote,
    recordsUrl: submissionRecordsRoute({ id }).href({
      query: { review_session_id: round === undefined ? undefined : String(round) },
    }),
    nominations,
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
  const correcting = form.text("action") === "correct";
  if (correcting || decision === "approve") {
    const typed = corrections(detail.build ?? null, form.data);
    if (!typed.valid) {
      failure.correction = { message: m.submissionMeasurementInvalid(), values: typed.values };
      return new ApiError(422);
    }
    let revision = form.integer("revision");
    try {
      if (typed.changes !== null) {
        const build = await load(
          buildsUpdate({
            client,
            headers: {
              ...writes,
              "If-Match": `"build-${detail.submission.build_id}-r${revision}"`,
            },
            path: { build_id: detail.submission.build_id },
            body: typed.changes,
          }),
        );
        revision = build.revision;
      }
    } catch (caught) {
      const error = refusal(caught);
      failure.correction = { message: errorMessage(error), values: typed.values };
      return error;
    }
    if (decision !== "approve") return "correct";
    try {
      await load(
        submissionsDecide({ client, headers: writes, path, body: { decision, revision } }),
      );
      return decision;
    } catch (caught) {
      const error = refusal(caught);
      failure.decision = {
        message: errorMessage(error),
        decision,
        reasons: [],
        fields: {},
        text: "",
      };
      return error;
    }
  }
  if (decision !== null) {
    const reasons = form.data.getAll("reasons").filter((code) => typeof code === "string");
    const fields = Object.fromEntries(
      reasons.map((code) => [
        code,
        form.data.getAll(`fields.${code}`).filter((field) => typeof field === "string"),
      ]),
    );
    try {
      await load(
        submissionsDecide({
          client,
          headers: writes,
          path,
          body: {
            decision,
            revision: form.integer("revision"),
            reasons: reasons.map((code) =>
              (fields[code]?.length ?? 0) > 0 ? { code, fields: fields[code] } : { code },
            ),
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
        fields,
        text: form.text("message"),
      };
      return error;
    }
  }
  if (form.text("action") === "converse") {
    const kind = form.text("kind") === "note" ? "note" : "message";
    const signed = form.text("signed") === "true";
    try {
      await load(
        submissionsConverse({
          client,
          headers: writes,
          path,
          body: {
            kind,
            body: form.text("body"),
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
