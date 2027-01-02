import { accessSubjectRoute, subjectKey } from "@/navigation/access";
import {
  creditedNameRoute,
  creatorRoute,
  creatorSuggestRoute,
  creditSuggestRoute,
} from "@/navigation/accounts";
import type { APIContext } from "astro";
import { ApiError } from "@/api-client/api-error";
import { loadEveryPage } from "@/api-client/pagination";
import {
  accountProfileClear,
  accountProfileGet,
  creatorCollections,
  creatorGet,
  creatorStats,
  creditedNameSummary,
  notificationSubscriptionCreate,
  notificationSubscriptionDelete,
} from "@/generated/sdk.gen";
import * as m from "@/locales/messages.gen";
import { load } from "./api";
import { loadBuildListing, type BuildsQuery } from "./builds";
import { apiSessionCookie } from "./cookies";
import { PostedForm } from "./posted-form";
import { signInHref, writeHeaders } from "./session";

/**
 * Loading for `/creators/[id]`, a person's page by public ID, and `/credits/[name]`,
 * the builds credited under a name whoever owns them. Each loader answers the page's redirects, and the first its POST
 * forms, with a `Response`, or returns what the page renders, with its
 * builds narrowed by `builds` as on the builds page.
 */

type Context = Pick<APIContext, "cookies" | "locals" | "request" | "url" | "redirect">;

export async function loadAccountPage(context: Context, id: string, builds: BuildsQuery) {
  const client = context.locals.api;
  const cookie = apiSessionCookie(context);
  const viewerHeaders = cookie === undefined ? {} : { Cookie: cookie };
  const profile = await load(
    creatorGet({ client, path: { creator_id: id }, headers: viewerHeaders }),
  );
  if (profile.canonical_id != null && profile.canonical_id !== id)
    return context.redirect(creatorRoute({ id: profile.canonical_id }).from(context.url), 308);

  const canModerate =
    !profile.hidden &&
    profile.claimed === true &&
    profile.viewer?.is_self !== true &&
    (context.locals.session?.permissions ?? []).includes("account.profile.moderate");

  if (context.request.method === "POST") {
    const headers = writeHeaders(context);
    if (headers === undefined) throw new ApiError(401);
    const form = await PostedForm.read(context.request);
    const action = form.text("action");
    if (action === "follow") {
      await load(
        notificationSubscriptionCreate({
          client,
          headers,
          body: { kind: "creator", creator_id: profile.id },
        }),
      );
    } else if (action === "unfollow") {
      await load(
        notificationSubscriptionDelete({
          client,
          headers,
          path: { subscription_id: form.id("subscription") },
        }),
      );
    } else if (action === "clear" && canModerate) {
      await load(
        accountProfileClear({
          client,
          headers: { ...headers, "If-Match": form.required("etag") },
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

  const accessKey =
    (context.locals.session?.permissions ?? []).includes("perm.subject.inspect") &&
    profile.claimed === true
      ? subjectKey({ account_id: profile.id })
      : null;
  const title = profile.hidden ? m.creatorHidden() : (profile.name ?? m.creatorUnnamed());
  const page = {
    title,
    canonicalPath: creatorRoute({ id: profile.id }).path,
    noindex: profile.hidden || context.url.searchParams.size > 0,
    profile,
    accessHref: accessKey === null ? null : accessSubjectRoute({ key: accessKey }).href(),
    manageHref:
      profile.hidden &&
      profile.claimed !== true &&
      (context.locals.session?.permissions ?? []).includes("account.claim.approve")
        ? creatorSuggestRoute({ id: profile.id }).href()
        : null,
    signInHref: signInHref(context.locals.requestedPath),
  };
  if (profile.hidden)
    return {
      ...page,
      stats: null,
      builds: null,
      moderation: null,
      collections: null,
    };

  const [stats, collections, listing, editor] = await Promise.all([
    load(creatorStats({ client, path: { creator_id: profile.id } })),
    // A creator has at most 200 collections.
    loadEveryPage((cursor) =>
      creatorCollections({
        client,
        path: { creator_id: profile.id },
        query: { cursor, page_size: 50 },
      }),
    ),
    loadBuildListing(context, { ...builds, creator_id: [profile.id] }),
    // Clearing sends the revision staff saw, so a later edit by the owner is not lost.
    canModerate
      ? accountProfileGet({ client, path: { account_id: profile.id }, headers: viewerHeaders })
      : null,
  ]);
  // A failed read only hides the staff action; the public page still renders.
  const etag = editor?.data === undefined ? null : editor.response?.headers.get("ETag");
  const moderation =
    etag == null ? null : { etag, confirming: creatorRoute.read(context.url).confirm === "clear" };
  return { ...page, stats, builds: listing, collections, moderation };
}

/**
 * The credited name in the address. Astro's route normalization preserves encoded commas but can
 * unwrap literal percent escapes, so decode the original request segment once.
 */
export function pathName({ locals, url }: Pick<Context, "locals" | "url">): string {
  const segment = /\/credits\/([^/]+)/.exec(
    new URL(locals.requestedPath, url.origin).pathname,
  )?.[1];
  try {
    return decodeURIComponent(segment ?? "");
  } catch {
    throw new ApiError(400);
  }
}

/**
 * `owner` narrows the builds to one visible owner's public ID, or with `unattributed` to the
 * credits no public profile owns. Any other owner is a 404.
 */
export async function loadCreditPage(
  context: Context,
  name: string,
  filter: { owner: string | null; unattributed: boolean },
  builds: BuildsQuery,
) {
  const client = context.locals.api;
  const cookie = apiSessionCookie(context);
  const summary = await load(
    creditedNameSummary({
      client,
      query: { name },
      headers: cookie === undefined ? {} : { Cookie: cookie },
    }),
  );
  const route = creditedNameRoute({ name: summary.name });
  // Names match ignoring case and Unicode spelling, so send each spelling to the credited one.
  if (name !== summary.name) return context.redirect(route.from(context.url), 308);

  // What nobody owns and the visitor hasn't already suggested an owner for.
  const pending = new Set(summary.viewer?.pending_credit_ids ?? []);
  const claimable = summary.unlinked_credits.filter(({ credit_id }) => !pending.has(credit_id));
  const { owner, unattributed } = filter;
  if (owner !== null && !summary.owners.some((candidate) => candidate.creator_id === owner))
    throw new ApiError(404);
  return {
    title: summary.name,
    canonicalPath: route.path,
    noindex: context.url.searchParams.size > 0,
    summary,
    builds: await loadBuildListing(context, {
      ...builds,
      creator_name_id: [summary.id],
      ...(unattributed ? { unattributed } : {}),
      ...(owner === null ? {} : { creator_id: [owner] }),
    }),
    suggestHref: claimable.length === 0 ? null : creditSuggestRoute({ name: summary.name }).href(),
  };
}
