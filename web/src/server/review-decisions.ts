import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import type { Client } from "@/generated/client";
import { errorMessage } from "@/api-client/mutation";
import { reviewRoute, type ReviewTab } from "@/navigation/review";
import {
  catalogueReportResolve,
  catalogueReportResolveRecord,
  catalogueReportTakeDown,
  creatorMergeUndo,
  creatorSuggestionApprove,
  creatorSuggestionReject,
  communityTagRevise,
  tagProposalReject,
  tagReviewReassign,
  tagReviewApprove,
  tagReviewDrop,
  tagReviewMap,
} from "@/generated/sdk.gen";
import type { ReportKind } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { load } from "./api";
import { PostedForm } from "./posted-form";
import { TAG_KINDS } from "./review-tags";
import { writeHeaders } from "./session";

// Kinds whose reports name a build; better-build reports name a record and post `record_id`.
const BUILD_REPORT_KINDS: readonly ReportKind[] = ["incorrect_data", "wrong_category", "invalid"];

/** Confirmations for the `done` query a decision redirects with. */
const DONE = {
  "report-fixed": { tab: "reports", notice: m.reportsFixedDone },
  "report-dismissed": { tab: "reports", notice: m.reportsDismissedDone },
  "report-take-down": { tab: "reports", notice: m.reportsTakenDown },
  "tag-define": { tab: "tags", notice: m.reviewTagDefined },
  "tag-reassign": { tab: "tags", notice: m.reviewTagReassigned },
  "tag-approve": { tab: "tags", notice: m.reviewTagApproved },
  "tag-map": { tab: "tags", notice: m.reviewTagMapped },
  "measurement-reject": { tab: "tags", notice: m.reviewTagDropped },
  "tag-drop": { tab: "tags", notice: m.reviewTagDropped },
  "person-approve": { tab: "people", notice: m.personApproved },
  "person-reject": { tab: "people", notice: m.personRejected },
  "merge-undo": { tab: "people", notice: m.personMergeUndone },
} satisfies Record<string, { tab: ReviewTab; notice: () => string }>;
type Decision = keyof typeof DONE;
const isDecision = (value: string): value is Decision => Object.hasOwn(DONE, value);

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;
type DecisionFailure = { message: string; status: number };

/** The confirmation for a `done` query, or null when it names no decision. */
export const decisionNotice = (done: string): string | null =>
  isDecision(done) ? DONE[done].notice() : null;

/**
 * Carry out the decision a `/review` form posts. Returns a redirect back to the same tab and
 * page, or why the decision failed, for the page to show. Islands send the same forms with
 * `Accept: application/json` to decide in place: they get 204, or the failure's message as
 * JSON, and never a page.
 */
export async function answerDecision(context: Context): Promise<Response | DecisionFailure> {
  const navigation = reviewRoute.at(context.url);
  const writes = writeHeaders(context);
  if (!writes) throw new ApiError(403);
  const form = await PostedForm.read(context.request);
  const action = form.text("action");

  const inPlace = context.request.headers.get("Accept") === "application/json";
  try {
    if (!isDecision(action)) return new Response(null, { status: 400 });
    const failed = await decide(context.locals.api, action, form, writes);
    if (inPlace) {
      // The name stays queued while some of its builds still hold it.
      return failed > 0
        ? Response.json({ message: m.reviewTagFailed({ count: failed }) }, { status: 409 })
        : new Response(null, { status: 204 });
    }
    // Name the queue, so one the page chose stays open once it empties.
    return context.redirect(
      navigation.update({
        done: action,
        mapped: action === "tag-map" ? form.optional("tag_key") : null,
        tab: DONE[action].tab,
        failed: failed > 0 ? failed : null,
      }),
      303,
    );
  } catch (caught) {
    const error = ApiError.from(caught);
    if (error.status === 401) throw error;
    if (inPlace) return Response.json({ message: errorMessage(error) }, { status: error.status });
    return { message: errorMessage(error), status: error.status };
  }
}

/** Make the decision; returns how many builds it couldn't change. */
async function decide(
  client: Client,
  action: Decision,
  form: PostedForm,
  writes: Record<string, string>,
): Promise<number> {
  switch (action) {
    case "report-take-down": {
      await load(
        catalogueReportTakeDown({
          client,
          headers: writes,
          path: { build_id: form.id("build_id") },
          body: { message: form.optional("reason") },
        }),
      );
      return 0;
    }
    case "report-fixed":
    case "report-dismissed": {
      const body = { outcome: action === "report-fixed" ? "actioned" : "dismissed" } as const;
      if (form.data.has("record_id")) {
        await load(
          catalogueReportResolveRecord({
            client,
            headers: writes,
            path: { record_id: form.id("record_id") },
            body,
          }),
        );
        return 0;
      }
      const kind = BUILD_REPORT_KINDS.find((value) => value === form.text("kind"));
      if (kind === undefined) throw new ApiError(400);
      await load(
        catalogueReportResolve({
          client,
          headers: writes,
          path: { build_id: form.id("build_id"), kind },
          body,
        }),
      );
      return 0;
    }
    case "tag-define": {
      await load(
        communityTagRevise({
          client,
          headers: writes,
          path: { tag_id: form.id("tag_id") },
          body: {
            revision: form.id("revision"),
            name: form.text("name"),
            description: form.text("description"),
          },
        }),
      );
      return 0;
    }
    case "tag-reassign": {
      const choices = form.ids("build_id").flatMap((build_id) => {
        const tags = form.ids(`targets-${build_id}`);
        const remove = form.data.has(`remove-${build_id}`);
        if (remove && tags.length > 0) throw new ApiError(400);
        return tags.length > 0 || remove ? [{ build_id, tags }] : [];
      });
      await load(
        tagReviewReassign({
          client,
          headers: writes,
          query: { tag_id: form.id("tag_id") },
          body: {
            revision: form.id("revision"),
            merge_into: form.text("merge_into") !== "" ? form.id("merge_into") : null,
            choices,
          },
        }),
      );
      return 0;
    }
    case "measurement-reject": {
      await load(
        tagProposalReject({
          client,
          headers: writes,
          path: { tag_id: form.id("tag_id") },
          body: { revision: form.id("revision") },
        }),
      );
      return 0;
    }
    case "tag-approve": {
      const proposal =
        form.text("tag_id") !== ""
          ? { id: form.id("tag_id"), revision: form.id("revision") }
          : null;
      const result = await load(
        tagReviewApprove({
          client,
          headers: writes,
          body: { name: form.text("name"), proposal },
        }),
      );
      return result.failed.length;
    }
    case "tag-map":
    case "tag-drop": {
      const kind = TAG_KINDS.find((value) => value === form.text("kind"));
      if (kind === undefined) throw new ApiError(400);
      const result =
        action === "tag-map"
          ? await load(
              tagReviewMap({
                client,
                headers: writes,
                body: { kind, name: form.text("name"), tag_key: form.text("tag_key") },
              }),
            )
          : await load(
              tagReviewDrop({ client, headers: writes, body: { kind, name: form.text("name") } }),
            );
      return result.failed.length;
    }
    case "person-approve": {
      const handles = form.data
        .keys()
        .toArray()
        .flatMap((key) => {
          const position = /^handle-(\d+)$/.exec(key)?.[1];
          const visibility = form.text(key);
          return position !== undefined && (visibility === "public" || visibility === "staff")
            ? [[position, visibility] as const]
            : [];
        });
      await load(
        creatorSuggestionApprove({
          client,
          headers: writes,
          path: { suggestion_id: form.id("suggestion_id") },
          body: {
            handles: Object.fromEntries(handles),
            credit_ids: form.texts("credit_id"),
            reassign: form.checked("reassign"),
          },
        }),
      );
      return 0;
    }
    case "person-reject":
    case "merge-undo": {
      const write = action === "person-reject" ? creatorSuggestionReject : creatorMergeUndo;
      await load(
        write({ client, headers: writes, path: { suggestion_id: form.id("suggestion_id") } }),
      );
      return 0;
    }
  }
}
