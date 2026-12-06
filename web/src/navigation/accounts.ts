import { integer, oneOf, text } from "./query";
import { defineDynamicRoute, defineRoute } from "./route";

const creatorListing = { view: oneOf(["table"]), page: integer };

export const creatorRoute = defineDynamicRoute("/creators/:id", {
  ...creatorListing,
  confirm: oneOf(["clear"]),
});

export const creditedNameRoute = defineDynamicRoute("/credits/:name", {
  ...creatorListing,
  claim: oneOf(["1"]),
  owner: text,
});

/** The owner filter for builds no public profile owns. */
export const UNATTRIBUTED = "none";

export const settingsRoute = defineRoute("/settings");
export const settingRoute = defineDynamicRoute("/settings/:section");
