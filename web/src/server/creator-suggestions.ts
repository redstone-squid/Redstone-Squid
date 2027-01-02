import type { AstroGlobal } from "astro";
import { ApiError } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import {
  creatorGet,
  creatorHandleForget,
  creatorHandles,
  creatorHandleVisibility,
  creatorHistory,
  creatorSuggest,
  creatorVisibilitySet,
  creditedNameSummary,
} from "@/generated/sdk.gen";
import type { DecisionInput, HandleInput, Platform, SuggestionInput } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import {
  creatorHistoryRoute,
  creatorRoute,
  creatorSuggestRoute,
  creditedNameRoute,
  creditSuggestRoute,
} from "@/navigation/accounts";
import { parseUuid } from "@/navigation/query";
import { load } from "./api";
import { pageLinks, readPageAddress } from "./pagination";
import { PostedForm } from "./posted-form";
import { requireSession, writeHeaders } from "./session";

/**
 * Loading for the forms that say who someone is: `/creators/[id]/suggest` and
 * `/credits/[name]/suggest`. Anyone signed in may suggest, and staff review it. What staff
 * enter themselves is approved as it is sent.
 */

type Context = Pick<
  AstroGlobal,
  "cookies" | "locals" | "request" | "url" | "redirect" | "response"
>;

/** An account or link as typed, and who staff let see it. */
type HandleRow = { platform: string; text: string; visibility: "public" | "staff" };

/** What the visitor typed, when the form failed. */
type TypedSuggestion = {
  message: string;
  name: string;
  handles: HandleRow[];
  source: string;
  person: { text: string; id: string };
  credits: string[];
};

const isStaff = (context: Context) =>
  (context.locals.session?.permissions ?? []).includes("account.claim.approve");

/** The rows with something typed. Each row posts its fields at the same position. */
function handleRows(form: PostedForm): HandleRow[] {
  // Unlike `texts`, this keeps blank values, so positions still match.
  const column = (name: string) =>
    form.data.getAll(name).map((value) => (typeof value === "string" ? value.trim() : ""));
  const platforms = column("handle_platform");
  const visibilities = column("handle_visibility");
  return column("handle_text")
    .map((text, index) => ({
      platform: platforms[index] ?? "",
      text,
      visibility: visibilities[index] === "staff" ? ("staff" as const) : ("public" as const),
    }))
    .filter((row) => row.text !== "");
}

const handleInputs = (rows: HandleRow[]): HandleInput[] =>
  rows.map(({ platform, text }) => ({
    text,
    platform: platform === "" ? null : (platform as Platform),
  }));

/** The page chosen in a `PersonField`, or the one whose address was pasted. */
function person(form: PostedForm): string {
  const pasted = /[\da-f]{8}-[\da-f-]{27}/i.exec(form.text("person"))?.[0];
  const id = parseUuid(form.text("person_id")) ?? parseUuid(pasted);
  if (id !== undefined) return id;
  const detail = m.personOtherMissing();
  throw new ApiError(422, { title: detail, status: 422, detail, code: "VALIDATION_ERROR" });
}

/** Approve everything the suggestion asks for, showing each handle to whoever staff chose. */
const approveAll = (rows: HandleRow[], creditIds: string[] = []): DecisionInput => ({
  handles: Object.fromEntries(
    rows.map((row, index) => [index, row.visibility === "staff" ? "staff" : "public"]),
  ),
  credit_ids: creditIds,
});

/** Send the form, or explain why it failed with what was typed. */
async function send(
  context: Context,
  form: PostedForm,
  write: () => Promise<unknown>,
): Promise<TypedSuggestion | null> {
  try {
    await write();
    return null;
  } catch (caught) {
    const error = ApiError.from(caught);
    if (error.status === 401 || (error.status === 400 && error.problem === undefined)) throw error;
    context.response.status = error.status;
    return {
      message: errorMessage(error),
      name: form.text("display_name"),
      handles: handleRows(form),
      source: form.text("source"),
      person: { text: form.text("person"), id: form.text("person_id") },
      credits: form.texts("credit_id"),
    };
  }
}

export async function loadCreatorSuggest(context: Context, id: string) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const profile = await load(creatorGet({ client, path: { creator_id: id }, headers }));
  if (profile.canonical_id != null && profile.canonical_id !== id)
    return context.redirect(creatorSuggestRoute({ id: profile.canonical_id }).from(context.url));
  const route = creatorRoute({ id });
  const own = context.locals.session?.user?.id;
  // Only its owner changes a claimed page, in their settings.
  if (profile.claimed === true) return context.redirect(route.href());
  const staff = isStaff(context);
  const { kind, confirm } = creatorSuggestRoute.read(context.url);

  let typed: TypedSuggestion | null = null;
  if (context.request.method === "POST") {
    const writes = writeHeaders(context);
    if (writes === undefined || own === undefined) throw new ApiError(401);
    const form = await PostedForm.read(context.request);
    let done: "saved" | "suggested" = "saved";
    const suggest = async (body: SuggestionInput) => {
      const sent = await load(
        creatorSuggest({ client, headers: writes, body: { source: form.text("source"), ...body } }),
      );
      // What staff suggest is settled at once, unless the page's owner has to answer first.
      if (sent.status === "pending") done = "suggested";
    };
    const handle = () => ({ creator_id: id, handle_id: form.id("handle") });
    const actions: Record<string, () => Promise<unknown>> = {
      details: () => {
        const rows = handleRows(form);
        const name = form.optional("display_name");
        return suggest({
          creator_id: id,
          display_name: name === profile.display_name ? null : name,
          handles: handleInputs(rows),
          removed_handle_ids: form.ids("removed_handle"),
          decision: staff ? approveAll(rows) : null,
        });
      },
      merge: () =>
        suggest({ creator_id: id, merge_creator_id: person(form), decision: staff ? {} : null }),
      me: () => suggest({ creator_id: own, merge_creator_id: id }),
      "handle-visibility": () =>
        load(
          creatorHandleVisibility({
            client,
            headers: writes,
            path: handle(),
            body: { public: form.text("public") === "true" },
          }),
        ),
      "handle-forget": () => load(creatorHandleForget({ client, headers: writes, path: handle() })),
      hide: () =>
        load(
          creatorVisibilitySet({
            client,
            headers: writes,
            path: { creator_id: id },
            body: { hidden: form.text("hidden") === "true" },
          }),
        ),
    };
    const action = form.text("action");
    const write = Object.hasOwn(actions, action) ? actions[action] : undefined;
    if (write === undefined) throw new ApiError(400);
    typed = await send(context, form, write);
    if (typed === null) return context.redirect(route.href({ query: { done } }), 303);
  }

  if (profile.hidden && !staff) throw new ApiError(404);
  const canHide = (context.locals.session?.permissions ?? []).includes("account.profile.moderate");
  return {
    profile,
    title: m.personSuggestTitle({ name: profile.name ?? m.creatorUnnamed() }),
    kind: kind ?? ("details" as const),
    staff,
    canHide,
    handles: staff
      ? await load(creatorHandles({ client, headers, path: { creator_id: id } }))
      : null,
    confirming: confirm,
    typed,
  };
}

export async function loadCreatorHistory(context: Context, id: string) {
  const client = context.locals.api;
  const profile = await load(creatorGet({ client, path: { creator_id: id } }));
  if (profile.canonical_id != null && profile.canonical_id !== id)
    return context.redirect(creatorHistoryRoute({ id: profile.canonical_id }).from(context.url));
  const address = readPageAddress(context.url.searchParams);
  const history = await load(creatorHistory({ client, path: { creator_id: id }, query: address }));
  return {
    name: profile.name ?? m.creatorUnnamed(),
    back: creatorRoute({ id }).href(),
    history,
    pagination: pageLinks(context.url, address, history),
  };
}

export async function loadCreditSuggest(context: Context, name: string) {
  const client = context.locals.api;
  const headers = { Cookie: requireSession(context) };
  const summary = await load(creditedNameSummary({ client, headers, query: { name } }));
  const own = context.locals.session?.user?.id;
  const staff = isStaff(context);
  const { kind } = creditSuggestRoute.read(context.url);
  const back = creditedNameRoute({ name: summary.name });
  const pending = new Set(summary.viewer?.pending_credit_ids ?? []);
  const credits = summary.unlinked_credits.filter(({ credit_id }) => !pending.has(credit_id));
  if (credits.length === 0) return context.redirect(back.href());

  let typed: TypedSuggestion | null = null;
  if (context.request.method === "POST") {
    const writes = writeHeaders(context);
    if (writes === undefined || own === undefined) throw new ApiError(401);
    const form = await PostedForm.read(context.request);
    typed = await send(context, form, async () => {
      const credit_ids = form.texts("credit_id");
      const rows = kind === "new" ? handleRows(form) : [];
      await load(
        creatorSuggest({
          client,
          headers: writes,
          body: {
            source: form.text("source"),
            credit_ids,
            // Nobody approves their own claim, staff included, unless another moderator agrees.
            ...(kind === undefined
              ? { creator_id: own }
              : {
                  decision: staff ? approveAll(rows, credit_ids) : null,
                  ...(kind === "listed"
                    ? { creator_id: person(form) }
                    : {
                        display_name: form.optional("display_name"),
                        handles: handleInputs(rows),
                      }),
                }),
          },
        }),
      );
    });
    if (typed === null) return context.redirect(back.href(), 303);
  }
  return {
    name: summary.name,
    title: m.personWhoTitle({ name: summary.name }),
    back: back.href(),
    kind: kind ?? ("me" as const),
    staff,
    credits,
    typed,
  };
}
