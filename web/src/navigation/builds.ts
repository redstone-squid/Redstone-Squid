import { integer, oneOf, repeated, text } from "./query";
import { defineDynamicRoute, defineRoute } from "./route";

/**
 * After a form, `done` names the notice and `decided_version` the release staff decided. `width`,
 * `height` and `depth` are the opening an expandable door is measured at.
 */
export const buildRoute = defineDynamicRoute("/builds/:id", {
  done: oneOf(["added", "pending", "decided", "merged"]),
  decided_version: text,
  width: integer,
  height: integer,
  depth: integer,
});
export const buildIterationRoute = defineDynamicRoute("/builds/:id/iterate");
export const buildEditRoute = defineDynamicRoute("/builds/:id/edit");
export const buildReportRoute = defineDynamicRoute("/builds/:id/report");
export const buildCategoryRoute = defineDynamicRoute("/builds/:id/category");
export const buildTakeDownRoute = defineDynamicRoute("/builds/:id/take-down");
export const draftRoute = defineDynamicRoute("/drafts/:id");
export const draftRecordsRoute = defineDynamicRoute("/drafts/:id/records");
export const draftPreviewRoute = defineDynamicRoute("/drafts/:id/preview", {
  removed_media: repeated,
});
export const submissionRoute = defineDynamicRoute("/submissions/:id", {
  review_session_id: text,
});
/** The records a submission would change, as a region its page fetches. */
export const submissionRecordsRoute = defineDynamicRoute("/submissions/:id/records", {
  review_session_id: text,
});
/**
 * The visitor's drafts, submissions and published builds, and where a submission starts.
 * `done=deleted` follows a deleted draft; `confirm` names the draft a visitor without
 * JavaScript is asked to confirm deleting; `page` pages the published builds and
 * `drafts_page` the drafts.
 */
export const myBuildsRoute = defineRoute("/me/builds", {
  done: oneOf(["deleted"]),
  confirm: text,
  drafts_page: integer,
  page: integer,
});
