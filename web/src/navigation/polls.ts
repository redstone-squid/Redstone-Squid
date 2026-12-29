import { integer, oneOf } from "./query";
import { defineDynamicRoute, defineRoute } from "./route";

/** Polls every server can vote in. Without `status`, the ones still open. */
export const pollsRoute = defineRoute("/polls", { status: oneOf(["closed"]), page: integer });
export const pollRoute = defineDynamicRoute("/polls/:id");
