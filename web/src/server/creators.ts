import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import {
  accountCreatorStats,
  accountProfileClear,
  accountProfileGet,
  accountPublicGet,
  buildsList,
  creatorAliasLookup,
  creatorCreditClaim,
  creatorNameSummary,
  notificationSubscriptionCreate,
  notificationSubscriptionDelete,
} from "@/generated/sdk.gen";
import { localizePath } from "@/locales/locale";
import * as m from "@/locales/messages.gen";
import { load } from "./api";
import { apiSessionCookie } from "./cookies";
import { pageLinks, readPageAddress } from "./pagination";
import { writeHeaders } from "./session";

/**
 * Loading for `/creators/[key]`, which is a person's page when `key` is an account's public ID
 * and a credited name's page otherwise. Each loader answers the page's POST forms and its
 * redirects with a `Response`, or returns what the page renders.
 */

const ACCOUNT_ID = /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i;

export const isAccountId = (key: string): boolean => ACCOUNT_ID.test(key);

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;

const accountPath = (id: string) => `/creators/${id}`;
const namePath = (name: string) => `/creators/${encodeURIComponent(name)}`;

/** One page of builds, numbered, or a 404 for a page past the end. */
async function buildPage(
  context: Context,
  query: { account_id?: string[]; creator_name_id?: number[] },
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

function signInHref(back: string): string {
  return `${localizePath("/sign-in")}?redirect_to=${encodeURIComponent(back)}`;
}

export async function loadAccountPage(context: Context, id: string) {
  const client = context.locals.api;
  const cookie = apiSessionCookie(context);
  const viewerHeaders = cookie === undefined ? {} : { Cookie: cookie };
  const profile = await load(
    accountPublicGet({ client, path: { account_id: id }, headers: viewerHeaders }),
  );
  if (profile.canonical_id != null && profile.canonical_id !== id)
    return context.redirect(
      localizePath(`${accountPath(profile.canonical_id)}${context.url.search}`),
      308,
    );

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
    const back = new URLSearchParams(context.url.searchParams);
    back.delete("confirm");
    return context.redirect(
      localizePath(`${accountPath(profile.id)}${back.size > 0 ? `?${back}` : ""}`),
      303,
    );
  }

  const title = profile.hidden
    ? m.creatorHidden()
    : (profile.display_name ?? profile.aliases?.[0]?.name ?? m.creatorUnnamed());
  const page = {
    title,
    canonicalPath: accountPath(profile.id),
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
      nameFilter: null,
    };

  // `?name=` narrows the builds to one of the names the creator is credited as.
  const nameFilter = context.url.searchParams.get("name");
  if (nameFilter !== null && !(profile.aliases ?? []).some((alias) => alias.name === nameFilter))
    throw new ApiError(404);
  const nameId =
    nameFilter === null
      ? null
      : (await load(creatorAliasLookup({ client, query: { name: nameFilter } }))).id;
  const [stats, listing, editor] = await Promise.all([
    load(accountCreatorStats({ client, path: { account_id: profile.id } })),
    buildPage(context, {
      account_id: [profile.id],
      ...(nameId === null ? {} : { creator_name_id: [nameId] }),
    }),
    // Clearing sends the revision staff saw, so a later edit by the owner is not lost.
    canModerate
      ? accountProfileGet({ client, path: { account_id: profile.id }, headers: viewerHeaders })
      : null,
  ]);
  // A failed read only hides the staff action; the public page still renders.
  const etag = editor?.data === undefined ? null : editor.response?.headers.get("ETag");
  const moderation =
    etag == null ? null : { etag, confirming: context.url.searchParams.get("confirm") === "clear" };
  return { ...page, stats, ...listing, moderation, nameFilter };
}

export async function loadNamePage(context: Context, key: string) {
  const client = context.locals.api;
  const cookie = apiSessionCookie(context);
  const summary = await load(
    creatorNameSummary({
      client,
      query: { name: key },
      headers: cookie === undefined ? {} : { Cookie: cookie },
    }),
  );
  // Once one creator owns every credit, their page filtered to this name stands in for it.
  // A claim can still change that, so the redirect is temporary.
  if (summary.account_id !== null)
    return new Response(null, {
      status: 302,
      headers: {
        Location: localizePath(
          `${accountPath(summary.account_id)}?${new URLSearchParams({ name: summary.name })}#builds`,
        ),
        "Cache-Control": "no-store",
      },
    });
  const path = namePath(summary.name);
  // Names match ignoring case and Unicode spelling, so send each spelling to the credited one.
  if (key !== summary.name)
    return context.redirect(localizePath(`${path}${context.url.search}`), 308);

  if (context.request.method === "POST") {
    const headers = writeHeaders(context);
    if (headers === undefined) throw new ApiError(401);
    const form = await context.request.formData();
    if (form.get("action") !== "claim") return new Response(null, { status: 400 });
    await load(creatorCreditClaim({ client, headers, path: { alias_id: summary.id } }));
    return context.redirect(localizePath(path), 303);
  }

  const listing = await buildPage(context, { creator_name_id: [summary.id] });
  return {
    title: summary.name,
    canonicalPath: path,
    noindex: context.url.searchParams.size > 0,
    summary,
    ...listing,
    signInHref: signInHref(`${localizePath(path)}?claim=1`),
    claiming: summary.viewer !== null && context.url.searchParams.get("claim") === "1",
  };
}
