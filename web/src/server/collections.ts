import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import {
  accountListFavourites,
  collectionsCreate,
  collectionsDelete,
  collectionsEntriesAdd,
  collectionsEntriesMove,
  collectionsEntriesNote,
  collectionsEntriesRemove,
  collectionsGet,
  collectionsList,
  collectionsUpdate,
} from "@/generated/sdk.gen";
import type {
  CatalogueTarget,
  CollectionSummary,
  CollectionVisibility,
  CreatorTarget,
} from "@/generated/types.gen";
import { addToCollectionRoute, collectionRoute, myCollectionsRoute } from "@/navigation/accounts";
import { load } from "./api";
import { apiSessionCookie } from "./cookies";
import { cursorLinks } from "./pagination";
import { requireSession, returnPath, writeHeaders } from "./session";

/**
 * Loading for `/collections/[id]`, `/me/collections` and `/collections/add`. Every write is a
 * POST form naming its `action`; edits to one collection send the `etag` the page was rendered
 * with, so a change made meanwhile in another tab fails instead of being overwritten.
 */

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;
type Target = CatalogueTarget | CreatorTarget;
type Failure = { message: string; status: number };

const VISIBILITIES = ["private", "unlisted", "public"] as const satisfies CollectionVisibility[];

const field = (form: FormData, name: string): string => {
  const value = form.get(name);
  return typeof value === "string" ? value.trim() : "";
};

/** A form field, or null when it was left empty. */
const optional = (form: FormData, name: string): string | null => {
  const value = field(form, name);
  return value === "" ? null : value;
};

function failureOf(caught: unknown): Failure {
  const error = ApiError.from(caught);
  if (error.status === 401 || error.status === 400) throw error;
  return { message: errorMessage(error), status: error.status };
}

/** The collection settings a form posted. */
function settings(form: FormData) {
  const visibility = VISIBILITIES.find((value) => value === field(form, "visibility"));
  return {
    title: field(form, "title"),
    description: optional(form, "description"),
    visibility: visibility ?? "private",
  };
}

/** A target a form or query names as `kind` and `id`, or null when it names none. */
function readTarget(kind: string, id: string): Target | null {
  if (kind === "creator") return /^[\da-f-]{36}$/i.test(id) ? { kind, id } : null;
  const number = Number(id);
  if (!Number.isSafeInteger(number) || number < 1) return null;
  return kind === "build" || kind === "record" || kind === "tag" ? { kind, id: number } : null;
}

async function readCollection(context: Context, id: string) {
  const cookie = apiSessionCookie(context);
  const response = collectionsGet({
    client: context.locals.api,
    path: { collection_id: id },
    headers: cookie === undefined ? {} : { Cookie: cookie },
  });
  const collection = await load(response);
  return { collection, etag: (await response).response?.headers.get("ETag") ?? null };
}

/**
 * The entry removed by the last form, offered back with its note at its old place. The page
 * renders it straight from the POST, since a note can be too long for the address.
 */
type Removed = { target: Target; note: string | null; title: string; before: string | null };

export async function loadCollection(context: Context, id: string) {
  const user = context.locals.session?.user ?? null;
  let failure: Failure | null = null;
  let removed: Removed | null = null;

  if (context.request.method === "POST") {
    const headers = writeHeaders(context);
    if (headers === undefined) throw new ApiError(401);
    const form = await context.request.formData();
    const write = { client: context.locals.api, path: { collection_id: id } };
    const ifMatch = { ...headers, "If-Match": field(form, "etag") };
    const entry = field(form, "entry_id");
    const back = (fragment?: string) =>
      context.redirect(collectionRoute({ id }).href({ query: { edit: "1" }, fragment }), 303);
    try {
      // An entry's move buttons name the entry to move before, or `end`, as their value.
      const move = form.get("move");
      switch (move === null ? form.get("action") : "move") {
        case "settings": {
          await load(collectionsUpdate({ ...write, headers: ifMatch, body: settings(form) }));
          return back();
        }
        case "note": {
          const note = optional(form, "note");
          await load(
            collectionsEntriesNote({
              ...write,
              headers: ifMatch,
              path: { collection_id: id, entry_id: entry },
              body: { note },
            }),
          );
          return back(`entry-${entry}`);
        }
        case "move": {
          await load(
            collectionsEntriesMove({
              ...write,
              headers: ifMatch,
              path: { collection_id: id, entry_id: entry },
              body: { before_entry_id: move === "end" || typeof move !== "string" ? null : move },
            }),
          );
          return back(`entry-${entry}`);
        }
        case "remove": {
          const target = readTarget(field(form, "kind"), field(form, "target"));
          try {
            await load(
              collectionsEntriesRemove({
                ...write,
                headers: ifMatch,
                path: { collection_id: id, entry_id: entry },
              }),
            );
          } catch (caught) {
            // Sending the form again, as a reload does, finds the entry already gone.
            if (ApiError.from(caught).status !== 404) throw caught;
          }
          if (target !== null)
            removed = {
              target,
              note: optional(form, "note"),
              title: field(form, "title"),
              before: optional(form, "restore_before"),
            };
          break;
        }
        case "restore": {
          const target = readTarget(field(form, "kind"), field(form, "target"));
          if (target === null) throw new ApiError(400);
          const added = collectionsEntriesAdd({
            ...write,
            headers: ifMatch,
            body: { target, note: optional(form, "note") },
          });
          const restored = await load(added);
          const before = field(form, "restore_before");
          const entryId = restored.entries.at(-1)?.id;
          if (before !== "" && entryId !== undefined)
            await load(
              collectionsEntriesMove({
                ...write,
                headers: {
                  ...headers,
                  "Idempotency-Key": crypto.randomUUID(),
                  "If-Match": (await added).response?.headers.get("ETag") ?? "",
                },
                path: { collection_id: id, entry_id: entryId },
                body: { before_entry_id: before },
              }),
            );
          return back(entryId === undefined ? undefined : `entry-${entryId}`);
        }
        case "delete": {
          await load(collectionsDelete({ ...write, headers: ifMatch }));
          return context.redirect(myCollectionsRoute.href(), 303);
        }
        default: {
          throw new ApiError(400);
        }
      }
    } catch (caught) {
      failure = failureOf(caught);
    }
  }

  const { collection, etag } = await readCollection(context, id);
  // Hidden profiles have no owner on the response, so their owners can't edit from here yet.
  const owned = user !== null && collection.owner?.id === user.id;
  const { edit, confirm } = collectionRoute.read(context.url);
  return {
    collection,
    etag,
    owned,
    editing: owned && (edit === "1" || failure !== null || removed !== null),
    confirmingDelete: owned && confirm === "delete",
    failure,
    removed,
    noindex: collection.visibility !== "public" || context.url.searchParams.size > 0,
  };
}

export async function loadMyCollections(context: Context) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  let failure: Failure | null = null;

  if (context.request.method === "POST") {
    const writes = writeHeaders(context);
    if (writes === undefined) throw new ApiError(401);
    const form = await context.request.formData();
    try {
      const created = await load(
        collectionsCreate({ client, headers: writes, body: settings(form) }),
      );
      return context.redirect(
        collectionRoute({ id: created.id }).href({ query: { edit: "1" } }),
        303,
      );
    } catch (caught) {
      failure = failureOf(caught);
    }
  }

  const cursor = context.url.searchParams.get("cursor") ?? undefined;
  const [collections, favourites] = await Promise.all([
    load(collectionsList({ client, headers, query: { cursor, page_size: 24 } })),
    load(accountListFavourites({ client, headers, query: { page_size: 4 } })),
  ]);
  return {
    collections,
    favourites,
    pagination: cursorLinks(context.url, collections),
    failure,
  };
}

/** The catalogue item `/collections/add` asks about, from its query. */
function addTarget(url: URL): Target | null {
  const { build, record, creator, tag } = addToCollectionRoute.read(url);
  const named = [
    build === undefined ? null : readTarget("build", String(build)),
    record === undefined ? null : readTarget("record", String(record)),
    creator === undefined ? null : readTarget("creator", creator),
    tag === undefined ? null : readTarget("tag", String(tag)),
  ].filter((target) => target !== null);
  return named.length === 1 ? (named[0] ?? null) : null;
}

/** Every collection the visitor owns, reading each page; an account has at most 200. */
async function allCollections(
  context: Context,
  headers: { Cookie: string },
  query: ReturnType<typeof targetQuery>,
) {
  const items: CollectionSummary[] = [];
  let cursor: string | undefined;
  do {
    const page = await load(
      collectionsList({
        client: context.locals.api,
        headers,
        query: { ...query, cursor, page_size: 50 },
      }),
    );
    items.push(...page.items);
    cursor = page.next?.cursor ?? undefined;
  } while (cursor !== undefined);
  return items;
}

const targetQuery = (target: Target) =>
  target.kind === "creator" ? { creator_id: target.id } : { [`${target.kind}_id`]: target.id };

/**
 * `/collections/add` lists every collection with a checkbox saying whether it holds the item;
 * submitting adds the item to newly checked ones and removes it from unchecked ones, and can
 * create one more collection holding it. Then it returns to `return`, the item's page.
 */
export async function loadAddToCollection(context: Context) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const target = addTarget(context.url);
  if (target === null) throw new ApiError(404);
  const everyCollection = () => allCollections(context, headers, targetQuery(target));
  let failure: Failure | null = null;

  if (context.request.method === "POST") {
    const writes = writeHeaders(context);
    if (writes === undefined) throw new ApiError(401);
    const form = await context.request.formData();
    const checked = new Set(form.getAll("collection").map(String));
    try {
      for (const collection of await everyCollection()) {
        const key = { "Idempotency-Key": crypto.randomUUID() };
        const path = { collection_id: collection.id };
        if (collection.entry_id === null && checked.has(collection.id))
          await load(
            collectionsEntriesAdd({
              client,
              headers: { ...writes, ...key },
              path,
              body: { target },
            }),
          );
        else if (collection.entry_id !== null && !checked.has(collection.id))
          await load(
            collectionsEntriesRemove({
              client,
              headers: { ...writes, ...key },
              path: { ...path, entry_id: collection.entry_id },
            }),
          );
      }
      const title = field(form, "title");
      if (title !== "")
        await load(
          collectionsCreate({
            client,
            headers: { ...writes, "Idempotency-Key": crypto.randomUUID() },
            body: { title, visibility: "private", first_entry: { target } },
          }),
        );
      return context.redirect(returnPath(form.get("return")), 303);
    } catch (caught) {
      failure = failureOf(caught);
    }
  }

  const back = returnPath(addToCollectionRoute.read(context.url).return);
  return { collections: await everyCollection(), back, failure };
}
