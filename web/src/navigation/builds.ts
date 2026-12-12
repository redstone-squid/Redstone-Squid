import { integer, oneOf, text } from "./query";
import { defineDynamicRoute, defineRoute } from "./route";

export const buildRoute = defineDynamicRoute("/builds/:id", {
  done: oneOf(["added", "pending", "decided"]),
  version: text,
});
export const buildIterationRoute = defineDynamicRoute("/builds/:id/iterate");
export const buildEditRoute = defineDynamicRoute("/builds/:id/edit");
export const buildReportRoute = defineDynamicRoute("/builds/:id/report");
export const buildCategoryRoute = defineDynamicRoute("/builds/:id/category");
export const draftRoute = defineDynamicRoute("/drafts/:id");
export const draftRecoveryRoute = defineDynamicRoute("/drafts/:id/recovery", {
  action: oneOf(["help", "delete"]),
});
export const draftRecordsRoute = defineDynamicRoute("/drafts/:id/records");
export const submissionRoute = defineDynamicRoute("/submissions/:id", {
  review_session_id: text,
});
/**
 * The visitor's drafts, submissions and published builds, and where a submission starts.
 * `done=deleted` follows a deleted draft; `page` pages the published builds.
 */
export const myBuildsRoute = defineRoute("/me/builds", { done: oneOf(["deleted"]), page: integer });
