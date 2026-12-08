import { oneOf, text } from "./query";
import { defineDynamicRoute, defineRoute } from "./route";

export const buildRoute = defineDynamicRoute("/builds/:id", {
  done: oneOf(["added", "pending", "decided"]),
  version: text,
});
export const buildIterationRoute = defineDynamicRoute("/builds/:id/iterate");
export const buildEditRoute = defineDynamicRoute("/builds/:id/edit");
export const buildReportRoute = defineDynamicRoute("/builds/:id/report");
export const draftsRoute = defineRoute("/drafts");
export const draftRoute = defineDynamicRoute("/drafts/:id");
export const draftRecordsRoute = defineDynamicRoute("/drafts/:id/records");
export const submissionRoute = defineDynamicRoute("/submissions/:id", {
  review_session_id: text,
});
export const myBuildsRoute = defineRoute("/me/builds");
export const mySubmissionsRoute = defineRoute("/me/submissions");
export const tagRoute = defineDynamicRoute("/tags/:slug");
