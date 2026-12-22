import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import {
  accountListSavedFilters,
  accountRemoveSavedFilter,
  accountSaveFilter,
  accountUpdateSavedFilter,
} from "@/generated/sdk.gen";
import type { CatalogueListing, SavedFilterDetail } from "@/generated/types.gen";
import { newSavedFilterRoute, savedFiltersRoute } from "@/navigation/accounts";
import { load } from "./api";
import { requireSession, requireWriteSession } from "./session";

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;

/** The visitor's saved filters for both listings, or null when signed out. */
export async function loadSavedFilters(
  context: Pick<Context, "locals">,
): Promise<SavedFilterDetail[] | null> {
  if (!context.locals.session?.user) return null;
  return load(accountListSavedFilters({ client: context.locals.api }));
}

type FilterForm = {
  listing: CatalogueListing;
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
    action: FormDataEntryValue | null,
  ) => Promise<string>,
): Promise<FilterForm | Response> {
  if (context.request.method !== "POST") return page;
  const headers = requireWriteSession(context);
  const form = await context.request.formData();
  const name = form.get("name");
  if (typeof name !== "string") throw new ApiError(400);
  const body = { name: name.trim(), is_default: form.has("default") };
  try {
    return context.redirect(await write(headers, body, form.get("action")), 303);
  } catch (caught) {
    const error = ApiError.from(caught);
    if (error.status === 401 || error.status === 404) throw error;
    const failure = { message: errorMessage(error), status: error.status };
    return { ...page, name: body.name, isDefault: body.is_default, failure };
  }
}

/** `/me/filters/new` saves the filters in its query, then returns to them at `href`. */
export async function loadNewSavedFilter(
  context: Context,
  href: (filter: Pick<SavedFilterDetail, "listing" | "query">) => string,
) {
  requireSession(context);
  const { listing, query } = newSavedFilterRoute.read(context.url);
  if (listing === undefined || query === undefined) throw new ApiError(404);
  const back = href({ listing, query });
  const page = { listing, name: "", isDefault: false, back, failure: null };
  return submit(context, page, async (headers, body) => {
    await load(
      accountSaveFilter({
        client: context.locals.api,
        headers,
        body: { listing, query, ...body },
      }),
    );
    return back;
  });
}

/** `/me/filters/[id]` renames or deletes one filter, or changes whether it is the default. */
export async function loadSavedFilter(context: Context, id: string | undefined) {
  requireSession(context);
  const saved = (await loadSavedFilters(context))?.find((filter) => filter.id === id);
  if (saved === undefined) throw new ApiError(404);
  const back = savedFiltersRoute.href();
  const { listing, name, is_default: isDefault } = saved;
  const page = { listing, name, isDefault, back, failure: null };
  return submit(context, page, async (headers, body, action) => {
    const request = { client: context.locals.api, headers, path: { filter_id: saved.id } };
    if (action === "delete") await load(accountRemoveSavedFilter(request));
    else await load(accountUpdateSavedFilter({ ...request, body }));
    return back;
  });
}
