import type { APIContext } from "astro";
import { omit } from "es-toolkit";
import { ApiError } from "@/api-client/api-error";
import { buildsChoices, buildsList, buildsOpenings } from "@/generated/sdk.gen";
import type { BuildsListData } from "@/generated/types.gen";
import { load } from "./api";
import { pageLinks, readPageAddress } from "./pagination";

/** What a build listing asks `/v1/builds` for, without the page address. */
export type BuildsQuery = Omit<NonNullable<BuildsListData["query"]>, "offset" | "page_size">;

/**
 * One numbered page of the builds matching `query`, with what its filter bar offers. An
 * opening the API cannot parse is the visitor's to fix, so it comes back as `openingError` for
 * the field and the listing ignores it. The page still answers 200, since the filters swap it
 * in place and the browser would log a 400 as an error. `lastPage` is set when the requested
 * page is past the end, which the page answers with a 404.
 */
export async function loadBuildListing(
  context: Pick<APIContext, "locals" | "url">,
  query: BuildsQuery,
) {
  const client = context.locals.api;
  const address = readPageAddress(context.url.searchParams);
  const filters = omit(query, ["sort", "opening"]);
  // Both reject an opening they cannot parse, so they are retried together.
  const search = (opening: BuildsQuery["opening"]) =>
    Promise.all([
      load(buildsList({ client, query: { ...query, opening, ...address } })),
      load(buildsChoices({ client, query: { ...filters, opening } })),
    ]);
  let openingError: string | undefined;
  const [[listing, choices], openings] = await Promise.all([
    search(query.opening).catch((caught: unknown) => {
      if (
        !(caught instanceof ApiError) ||
        caught.status !== 400 ||
        (query.opening ?? "") === "" ||
        caught.problem?.code !== "INVALID_QUERY" ||
        !caught.fieldErrors.some((issue) => issue.field === "opening")
      )
        throw caught;
      openingError = caught.message;
      return search(undefined);
    }),
    filters.category?.includes("Door") ? load(buildsOpenings({ client, query: filters })) : [],
  ]);
  const { last, ...pagination } = pageLinks(context.url, address, listing);
  // An old link, or a listing that shrank, can ask for a page past the end.
  const lastPage = listing.items.length === 0 ? last : null;
  return { listing, choices, openings, openingError, pagination, lastPage };
}
