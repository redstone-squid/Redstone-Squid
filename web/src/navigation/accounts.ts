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

/**
 * A settings page. After a form succeeds, `done` names the notice to show; `confirm` names the
 * action a page without JavaScript is asking the visitor to confirm. Linking a sign-in account
 * comes back with the API's `auth_error`, and `merge_offer` when the account it found belongs
 * to another of the visitor's accounts.
 */
export const settingRoute = defineDynamicRoute("/settings/:section", {
  done: text,
  confirm: text,
  page: integer,
  auth_error: text,
  merge_offer: text,
});

/**
 * The visitor's favourite builds, newest first. After a removal, `removed` names the build so
 * the page can offer to put it back.
 */
export const favouritesRoute = defineRoute("/me/favourites", {
  view: oneOf(["table"]),
  cursor: text,
  removed: integer,
});
