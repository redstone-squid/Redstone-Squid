import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import { APPROVE_NAME, DROP_NAME, readNameField } from "@/features/catalogue/review/names";
import {
  tagReviewApprove,
  tagReviewDrop,
  tagReviewMap,
  tagReviewOneOffs,
} from "@/generated/sdk.gen";
import type { MappingResponse } from "@/generated/types.gen";
import * as m from "@/locales/messages-workspace.gen";
import { namesRoute, reviewCounts } from "@/navigation/review";
import { load } from "@/server/api";
import { pageLinks, readPageAddress } from "@/server/pagination";
import { PostedForm } from "@/server/posted-form";
import { loadTagChoices } from "@/server/review-tags";
import { requireSession, requireWriteSession } from "@/server/session";

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;

/** Make every chosen change, one after another since names can share a build. Returns how many builds couldn't change. */
async function saveNames(context: Context, form: PostedForm): Promise<number> {
  const client = context.locals.api;
  const headers = requireWriteSession(context);
  let failed = 0;
  for (const [field, value] of form.data) {
    const row = readNameField(field);
    if (row === null || typeof value !== "string" || value === "") continue;
    let result: MappingResponse;
    if (value === DROP_NAME) result = await load(tagReviewDrop({ client, headers, body: row }));
    else if (value === APPROVE_NAME)
      result = await load(tagReviewApprove({ client, headers, body: { name: row.name } }));
    else result = await load(tagReviewMap({ client, headers, body: { ...row, tag_key: value } }));
    failed += result.failed.length;
  }
  return failed;
}

/** Loading for `/review/names`: the tag names only one build uses, and saving what they become. */
export async function loadNames(context: Context) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const { session } = context.locals;
  const counts = reviewCounts(session?.counts.review_queues);
  if (!Object.hasOwn(counts, "names")) throw new ApiError(403);
  const navigation = namesRoute.at(context.url);

  let failure: { message: string; status: number; chosen: Record<string, string[]> } | null = null;
  if (context.request.method === "POST") {
    const form = await PostedForm.read(context.request);
    try {
      const failed = await saveNames(context, form);
      return context.redirect(
        navigation.update({ done: "saved", failed: failed > 0 ? failed : null }),
        303,
      );
    } catch (caught) {
      const error = ApiError.from(caught);
      if (error.status === 401) throw error;
      // Names saved before the failure have left the list; the rest keep what was chosen.
      failure = {
        message: errorMessage(error),
        status: error.status,
        chosen: Object.fromEntries(form.data.keys().map((name) => [name, form.texts(name)])),
      };
    }
  }

  const { show, done, failed = 0 } = namesRoute.read(context.url);
  const address = readPageAddress(context.url.searchParams);
  const [listing, choices] = await Promise.all([
    load(
      tagReviewOneOffs({
        client,
        headers,
        query: { ...address, suggested: show === undefined ? undefined : show === "suggested" },
      }),
    ),
    loadTagChoices(context),
  ]);
  const { last, ...pagination } = pageLinks(context.url, address, listing);
  // Saving the last names of the last page comes back to a page past the end.
  if (failure === null && listing.items.length === 0 && address.offset > 0) {
    const page = last !== null && last.page <= address.offset / address.page_size ? last.page : 1;
    return context.redirect(navigation.update({ page: page === 1 ? null : page }), 303);
  }
  const view = (value: typeof show, label: string) => ({
    label,
    href: navigation.update({ show: value ?? null, page: null, done: null, failed: null }),
    current: show === value,
  });
  const permissions = new Set(session?.permissions);
  return {
    counts: { ...counts, names: listing.total },
    names: listing.items,
    choices,
    pagination,
    failure,
    notice: failure === null && done === "saved" ? m.namesSaved() : null,
    unchanged: failure === null && failed > 0 ? m.reviewTagFailed({ count: failed }) : null,
    views: [
      view(undefined, m.namesAll()),
      view("suggested", m.namesSuggested()),
      view("other", m.namesOther()),
    ],
    canApprove: permissions.has("tag.proposal.approve"),
    canReject: permissions.has("tag.proposal.reject"),
  };
}
