import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import {
  accountListSavedFilters,
  accountRemoveSavedFilter,
  accountSaveFilter,
  accountUpdateSavedFilter,
} from "@/generated/sdk.gen";
import type { SavedFilterCreate, SavedFilterDetail } from "@/generated/types.gen";
import { newSavedFilterRoute, savedFiltersRoute } from "@/navigation/accounts";
import { load } from "./api";
import { pathUuid } from "./path-id";
import { PostedForm } from "./posted-form";
import { requireSession, requireWriteSession, returnPath } from "./session";

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;

/** The visitor's saved filters for both listings, or null when signed out. */
export async function loadSavedFilters(
  context: Pick<Context, "locals">,
): Promise<SavedFilterDetail[] | null> {
  if (!context.locals.session?.user) return null;
  return load(accountListSavedFilters({ client: context.locals.api }));
}

/** `/me/filters` lists the visitor's filters and deletes the one its form names. */
export async function loadSavedFilterList(context: Context) {
  requireSession(context);
  if (context.request.method === "POST") {
    const headers = requireWriteSession(context);
    const form = await PostedForm.read(context.request);
    const path = { filter_id: form.required("delete") };
    await load(accountRemoveSavedFilter({ client: context.locals.api, headers, path }));
    return context.redirect(savedFiltersRoute.href(), 303);
  }
  return {
    saved: (await loadSavedFilters(context)) ?? [],
    confirming: savedFiltersRoute.read(context.url).confirm,
  };
}

type FilterForm = {
  listing: SavedFilterDetail["filter"]["listing"];
  name: string;
  isDefault: boolean;
  back: string;
  failure: { message: string; status: number } | null;
};

/** Run a posted form's write and go to `done`, or return the form to show again. */
async function submit(
  context: Context,
  page: FilterForm,
  write: (
    headers: Record<string, string>,
    body: { name: string; is_default: boolean },
  ) => Promise<string>,
): Promise<FilterForm | Response> {
  if (context.request.method !== "POST") return page;
  const headers = requireWriteSession(context);
  const form = await context.request.formData();
  const name = form.get("name");
  if (typeof name !== "string") throw new ApiError(400);
  const body = { name: name.trim(), is_default: form.has("default") };
  try {
    return context.redirect(await write(headers, body), 303);
  } catch (caught) {
    const error = ApiError.from(caught);
    if (error.status === 401 || error.status === 404) throw error;
    const failure = { message: errorMessage(error), status: error.status };
    return { ...page, name: body.name, isDefault: body.is_default, failure };
  }
}

/**
 * `/me/filters/new` saves the filters of the listing its query names, then returns there.
 * `read` reads a listing's address, or gives null for any other page's.
 */
export async function loadNewSavedFilter(
  context: Context,
  read: (href: string) => SavedFilterCreate["filter"] | null,
) {
  requireSession(context);
  const back = returnPath(newSavedFilterRoute.read(context.url).return);
  const filter = read(back);
  if (filter === null) throw new ApiError(404);
  const page = { listing: filter.listing, name: "", isDefault: false, back, failure: null };
  return submit(context, page, async (headers, body) => {
    await load(
      accountSaveFilter({ client: context.locals.api, headers, body: { filter, ...body } }),
    );
    return back;
  });
}

/** One of the visitor's saved filters; any other ID is a 404. */
export async function requireSavedFilter(
  context: Pick<Context, "cookies" | "locals">,
  id: string | undefined,
): Promise<SavedFilterDetail> {
  requireSession(context);
  const key = pathUuid(id);
  const saved = (await loadSavedFilters(context))?.find((filter) => filter.id === key);
  if (saved === undefined) throw new ApiError(404);
  return saved;
}

/** `/me/filters/[id]` renames one filter or changes whether it is the default. */
export async function loadSavedFilter(context: Context, id: string | undefined) {
  const saved = await requireSavedFilter(context, id);
  const back = savedFiltersRoute.href();
  const { filter, name, is_default: isDefault } = saved;
  const page = { listing: filter.listing, name, isDefault, back, failure: null };
  return submit(context, page, async (headers, body) => {
    const path = { filter_id: saved.id };
    await load(accountUpdateSavedFilter({ client: context.locals.api, headers, path, body }));
    return back;
  });
}
