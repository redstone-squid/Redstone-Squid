import { creditedNameRoute, creatorRoute } from "@/navigation/accounts";
import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import {
  accountCreatorStats,
  accountProfileClear,
  accountProfileGet,
  accountPublicCollections,
  accountPublicGet,
  buildsList,
  creatorCreditClaim,
  creatorNameSummary,
  notificationSubscriptionCreate,
  notificationSubscriptionDelete,
} from "@/generated/sdk.gen";
import * as m from "@/locales/messages.gen";
import { load } from "./api";
import { apiSessionCookie } from "./cookies";
import { pageLinks, readPageAddress } from "./pagination";
import { signInHref, writeHeaders } from "./session";

/**
 * Loading for `/creators/[id]`, a person's page by public account ID, and `/credits/[name]`,
 * the builds credited under a name whoever owns them. Each loader answers the page's POST
 * forms and its redirects with a `Response`, or returns what the page renders.
 */

const ACCOUNT_ID = /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i;

export const isAccountId = (key: string): boolean => ACCOUNT_ID.test(key);

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;

/** One page of builds, numbered, or a 404 for a page past the end. */
async function buildPage(
  context: Context,
  query: { account_id?: string[]; creator_name_id?: number[]; unattributed?: boolean },
) {
  const address = readPageAddress(context.url.searchParams);
  const builds = await load(
    buildsList({ client: context.locals.api, query: { ...address, ...query } }),
  );
  const { last, ...pagination } = pageLinks(context.url, address, builds);
  // An old link, or a listing that shrank, can ask for a page past the end.
  if (builds.items.length === 0 && last !== null) throw new ApiError(404);
  return { builds, pagination };
}

export async function loadAccountPage(context: Context, id: string) {
  const client = context.locals.api;
  const cookie = apiSessionCookie(context);
  const viewerHeaders = cookie === undefined ? {} : { Cookie: cookie };
  const profile = await load(
    accountPublicGet({ client, path: { account_id: id }, headers: viewerHeaders }),
  );
  if (profile.canonical_id != null && profile.canonical_id !== id)
    return context.redirect(creatorRoute({ id: profile.canonical_id }).from(context.url), 308);

  const canModerate =
    !profile.hidden &&
    profile.viewer?.is_self !== true &&
    (context.locals.session?.permissions ?? []).includes("account.profile.moderate");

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
          body: { kind: "creator", creator_id: profile.id },
        }),
      );
    } else if (action === "unfollow") {
      const subscription = Number(form.get("subscription"));
      if (!Number.isSafeInteger(subscription)) return new Response(null, { status: 400 });
      await load(
        notificationSubscriptionDelete({
          client,
          headers,
          path: { subscription_id: subscription },
        }),
      );
    } else if (action === "clear" && canModerate) {
      const etag = form.get("etag");
      if (typeof etag !== "string") return new Response(null, { status: 400 });
      await load(
        accountProfileClear({
          client,
          headers: { ...headers, "If-Match": etag },
          path: { account_id: profile.id },
        }),
      );
    } else {
      return new Response(null, { status: 400 });
    }
    return context.redirect(
      creatorRoute({ id: profile.id }).from(context.url, { query: { confirm: null } }),
      303,
    );
  }

  const title = profile.hidden
    ? m.creatorHidden()
    : (profile.display_name ?? profile.aliases?.[0]?.name ?? m.creatorUnnamed());
  const page = {
    title,
    canonicalPath: creatorRoute({ id: profile.id }).path,
    noindex: profile.hidden || context.url.searchParams.size > 0,
    profile,
    signInHref: signInHref(context.locals.requestedPath),
  };
  if (profile.hidden)
    return {
      ...page,
      stats: null,
      builds: null,
      pagination: null,
      moderation: null,
      collections: null,
    };

  const [stats, collections, listing, editor] = await Promise.all([
    load(accountCreatorStats({ client, path: { account_id: profile.id } })),
    load(
      accountPublicCollections({
        client,
        path: { account_id: profile.id },
        query: { page_size: 50 },
      }),
    ),
    buildPage(context, { account_id: [profile.id] }),
    // Clearing sends the revision staff saw, so a later edit by the owner is not lost.
    canModerate
      ? accountProfileGet({ client, path: { account_id: profile.id }, headers: viewerHeaders })
      : null,
  ]);
  // A failed read only hides the staff action; the public page still renders.
  const etag = editor?.data === undefined ? null : editor.response?.headers.get("ETag");
  const moderation =
    etag == null ? null : { etag, confirming: creatorRoute.read(context.url).confirm === "clear" };
  return { ...page, stats, ...listing, collections, moderation };
}

/**
 * `owner` narrows the builds to one visible owner's public ID, or with `unattributed` to the
 * credits no public profile owns. Any other owner is a 404.
 */
export async function loadCreditPage(
  context: Context,
  name: string,
  filter: { owner: string | null; unattributed: boolean },
) {
  const client = context.locals.api;
  const cookie = apiSessionCookie(context);
  const summary = await load(
    creatorNameSummary({
      client,
      query: { name },
      headers: cookie === undefined ? {} : { Cookie: cookie },
    }),
  );
  const route = creditedNameRoute({ name: summary.name });
  // Names match ignoring case and Unicode spelling, so send each spelling to the credited one.
  if (name !== summary.name) return context.redirect(route.from(context.url), 308);

  if (context.request.method === "POST") {
    const headers = writeHeaders(context);
    if (headers === undefined) throw new ApiError(401);
    const form = await context.request.formData();
    if (form.get("action") !== "claim") return new Response(null, { status: 400 });
    await load(creatorCreditClaim({ client, headers, path: { alias_id: summary.id } }));
    return context.redirect(route.href(), 303);
  }

  const { owner, unattributed } = filter;
  if (owner !== null && !summary.owners.some((candidate) => candidate.account_id === owner))
    throw new ApiError(404);
  const listing = await buildPage(context, {
    creator_name_id: [summary.id],
    ...(unattributed ? { unattributed } : {}),
    ...(owner === null ? {} : { account_id: [owner] }),
  });
  return {
    title: summary.name,
    canonicalPath: route.path,
    noindex: context.url.searchParams.size > 0,
    summary,
    ...listing,
    signInHref: signInHref(route.href({ query: { claim: "1" } })),
    claiming: summary.viewer !== null && route.read(context.url).claim === "1",
  };
}
