import { integer, oneOf, text } from "./query";
import { defineDynamicRoute, defineRoute } from "./route";

export const requestsRoute = defineRoute("/me/requests", {
  tab: oneOf(["submissions", "people"]),
  status: oneOf(["active"]),
  suggestion: integer,
  page: integer,
});

const creatorListing = { view: oneOf(["table"]), page: integer };

export const creatorRoute = defineDynamicRoute("/creators/:id", {
  ...creatorListing,
  confirm: oneOf(["clear"]),
  done: oneOf(["suggested", "saved"]),
});

/** The form to change a page nobody has claimed. `kind` is absent for its name and accounts. */
export const creatorSuggestRoute = defineDynamicRoute("/creators/:id/suggest", {
  kind: oneOf(["merge", "me"]),
  /** The handle whose removal the page is asking about, without JavaScript. */
  confirm: integer,
});

export const creatorHistoryRoute = defineDynamicRoute("/creators/:id/history", { page: integer });

export const creditedNameRoute = defineDynamicRoute("/credits/:name", {
  ...creatorListing,
  owner: text,
});

/** The form to say whose builds a name credits. `kind` is absent for the visitor's own. */
export const creditSuggestRoute = defineDynamicRoute("/credits/:name/suggest", {
  kind: oneOf(["listed", "new"]),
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

/** The visitor's saved filters for the builds and records listings. */
export const savedFiltersRoute = defineRoute("/me/filters", { confirm: text });

/** The form that names and saves the filters of the listing at `return`. */
export const newSavedFilterRoute = defineRoute("/me/filters/new", { return: text });

/** One saved filter's settings. The bot links to `/me/filters/:id/open`, which lists its results. */
export const savedFilterRoute = defineDynamicRoute("/me/filters/:id");

/** A collection. `edit=1` shows its owner the editing controls. */
export const collectionRoute = defineDynamicRoute("/collections/:id", {
  edit: oneOf(["1"]),
  confirm: oneOf(["delete"]),
});

/** The visitor's collections, with their favourites first. */
export const myCollectionsRoute = defineRoute("/me/collections");

/** The form that names and creates a collection, for visitors without JavaScript. */
export const newCollectionRoute = defineRoute("/me/collections/new");

/**
 * Which of the visitor's collections hold one catalogue item, named by exactly one of `build`,
 * `record`, `creator` and `tag`. Saving returns to `return`, the item's page.
 */
export const addToCollectionRoute = defineRoute("/collections/add", {
  return: text,
  build: integer,
  record: integer,
  creator: text,
  tag: integer,
});
