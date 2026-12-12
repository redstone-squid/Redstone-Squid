import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import {
  buildsList,
  notificationSubscriptionCreate,
  notificationSubscriptionDelete,
  recordsList,
  tagsList,
  tagsLookup,
} from "@/generated/sdk.gen";
import type { TagSemanticKind, TagSummary, TagsListData } from "@/generated/types.gen";
import { officialTagRoute, tagsRoute } from "@/navigation/tags";
import { load } from "./api";
import { apiSessionCookie } from "./cookies";
import { signInHref, writeHeaders } from "./session";

/**
 * Loading for the pattern and restriction pages and `/tags`. Every kind fits on one page, so
 * listings load the whole kind and the page filters it; a tag page answers its follow forms.
 */

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;
type Official = Extract<TagSemanticKind, "pattern" | "restriction">;

/** Every published tag matching `query`, across pages. */
export async function allTags(context: Context, query: NonNullable<TagsListData["query"]>) {
  const items: TagSummary[] = [];
  let cursor: string | undefined;
  do {
    const page = await load(
      tagsList({ client: context.locals.api, query: { ...query, cursor, page_size: 50 } }),
    );
    items.push(...page.items);
    cursor = page.next?.cursor ?? undefined;
  } while (cursor !== undefined);
  return items;
}

/**
 * Every pattern or restriction in rules order, and with `q`, the IDs of those whose name or
 * alias starts with it. Restrictions keep a whole family when one tier matches, which the page
 * decides from these IDs.
 */
export async function loadOfficialTags(context: Context, kind: Official, q: string) {
  const [tags, matches] = await Promise.all([
    allTags(context, { kind, authority: "official", sort: "rules" }),
    q === "" ? null : allTags(context, { kind, authority: "official", q }),
  ]);
  return { tags, matches: matches?.map((tag) => tag.id) ?? null };
}

/** Community tags by name, and with `q`, official tags matching it too, grouped by the page. */
export async function loadCommunityTags(context: Context, q: string) {
  const [community, official] = await Promise.all([
    allTags(context, { authority: "user", sort: "display", ...(q === "" ? {} : { q }) }),
    q === "" ? [] : allTags(context, { authority: "official", sort: "rules", q }),
  ]);
  return { community, official };
}

/**
 * One tag's page. Another kind's slug, or a stale one, redirects to the tag's own page. A
 * restriction in a family also loads the family's tiers, strongest first.
 */
export async function loadTagPage(context: Context, slug: string, kind: Official) {
  const client = context.locals.api;
  const cookie = apiSessionCookie(context);
  const tag = await load(
    tagsLookup({
      client,
      query: { slug },
      headers: cookie === undefined ? {} : { Cookie: cookie },
    }),
  );
  const route = officialTagRoute(tag);
  if (route === null) return context.redirect(tagsRoute.href({ query: { q: tag.name } }), 302);
  if (tag.kind !== kind || tag.slug !== slug) return context.redirect(route.from(context.url), 308);

  if (context.request.method === "POST") {
    const headers = writeHeaders(context);
    if (headers === undefined) throw new ApiError(401);
    const form = await context.request.formData();
    const action = form.get("action");
    if (action === "follow") {
      await load(
        notificationSubscriptionCreate({
          client,
          headers,
          body: { kind: "record_filter", filter: { tags: [{ tag_id: tag.id }] } },
        }),
      );
    } else if (action === "unfollow") {
      const subscription = tag.viewer?.filter_subscription_id;
      if (subscription == null) return new Response(null, { status: 400 });
      await load(
        notificationSubscriptionDelete({
          client,
          headers,
          path: { subscription_id: subscription },
        }),
      );
    } else {
      return new Response(null, { status: 400 });
    }
    return context.redirect(route.from(context.url), 303);
  }

  const [builds, records, family] = await Promise.all([
    load(buildsList({ client, query: { tag_slug: [slug], sort: "newest", page_size: 6 } })),
    load(recordsList({ client, query: { tag_slug: [slug], page_size: 10 } })),
    tag.family == null
      ? []
      : allTags(context, { kind: "restriction", authority: "official", sort: "rules" }),
  ]);
  return {
    tag,
    builds: builds.items,
    records: records.items,
    family: family.filter((tier) => tier.family?.key === tag.family?.key),
    canonicalPath: route.path,
    signInHref: signInHref(context.locals.requestedPath),
  };
}
