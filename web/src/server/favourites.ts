import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import {
  accountListFavourites,
  accountMatchingFavourites,
  accountRemoveFavourite,
  accountSaveFavourite,
  buildsGet,
} from "@/generated/sdk.gen";
import { favouritesRoute } from "@/navigation/accounts";
import { load } from "./api";
import { cursorLinks } from "./pagination";
import { requireSession, writeHeaders } from "./session";

/**
 * Loading for `/me/favourites` and the favourite toggle on build pages. Both write through
 * POST forms whose `favourite` field is `add` or `remove`.
 */

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;

const PAGE_SIZE = 24;

/** Add or remove one favourite as a form asked, or throw 400 for any other form. */
export async function writeFavourite(context: Context, form: FormData): Promise<void> {
  const headers = writeHeaders(context);
  if (headers === undefined) throw new ApiError(401);
  const id = Number(form.get("build_id"));
  if (!Number.isSafeInteger(id) || id < 1) throw new ApiError(400);
  const options = { client: context.locals.api, headers, path: { build_id: id } };
  const action = form.get("favourite");
  if (action === "add") await load(accountSaveFavourite(options));
  else if (action === "remove") await load(accountRemoveFavourite(options));
  else throw new ApiError(400);
}

/** Whether a signed-in visitor has favourited the build, or null for anonymous visitors. */
export async function isFavourite(context: Context, buildId: number): Promise<boolean | null> {
  if (!context.locals.session?.user) return null;
  const matching = await load(
    accountMatchingFavourites({
      client: context.locals.api,
      headers: { Cookie: requireSession(context) },
      query: { build_ids: [buildId] },
    }),
  );
  return matching.includes(buildId);
}

export async function loadFavourites(context: Context) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const navigation = favouritesRoute.at(context.url);

  if (context.request.method === "POST") {
    const form = await context.request.formData();
    await writeFavourite(context, form);
    const removed = form.get("favourite") === "remove" ? Number(form.get("build_id")) : null;
    return context.redirect(navigation.update({ removed }), 303);
  }

  const { view, cursor, removed } = favouritesRoute.read(context.url);
  const [listing, undo] = await Promise.all([
    load(accountListFavourites({ client, headers, query: { cursor, page_size: PAGE_SIZE } })),
    // A removal's notice names the build; one that has since gone just loses its notice.
    removed === undefined
      ? null
      : buildsGet({ client, path: { build_id: removed } }).then((result) => result.data ?? null),
  ]);
  // A cursor whose page emptied as favourites were removed starts again from the newest.
  if (listing.items.length === 0 && cursor !== undefined)
    return context.redirect(navigation.update({ cursor: null }), 303);
  return {
    listing,
    view: view ?? "cards",
    viewLinks: {
      cards: navigation.update({ view: null }),
      table: navigation.update({ view: "table" }),
    },
    pagination: cursorLinks(context.url, listing),
    undo,
  };
}
