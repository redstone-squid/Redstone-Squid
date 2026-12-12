import type { AstroGlobal } from "astro";
import { ApiError, type ApiResult } from "@/api-client/api-error";
import { errorMessage } from "@/api-client/mutation";
import { settingRoute } from "@/navigation/accounts";
import { signInRoute } from "@/navigation/site";
import * as m from "@/locales/messages.gen";
import { load } from "./api";
import { writeHeaders } from "./session";

type Context = Pick<
  AstroGlobal,
  "cookies" | "locals" | "request" | "url" | "redirect" | "response"
>;

/** An unavailable integration leaves the other account settings usable. */
export async function loadIntegration<T>(call: Promise<ApiResult<T>>): Promise<T | null> {
  try {
    return await load(call);
  } catch (error) {
    if (error instanceof ApiError && error.status === 503) return null;
    throw error;
  }
}

/** One submitted settings form: its fields, and the headers its API write needs. */
export class SettingsForm {
  constructor(
    readonly data: FormData,
    readonly headers: Record<string, string>,
  ) {}

  /** The trimmed value, or "" when the field is missing. */
  text(name: string): string {
    const value = this.data.get(name);
    return typeof value === "string" ? value.trim() : "";
  }

  /** The trimmed value, or null when it is blank, which the API reads as "clear". */
  optional(name: string): string | null {
    const value = this.text(name);
    return value === "" ? null : value;
  }

  checked(name: string): boolean {
    return this.data.get(name) === "on";
  }

  /** A positive integer field. Anything else is a malformed form, answered with a 400. */
  id(name: string): number {
    const value = Number(this.text(name));
    if (!Number.isSafeInteger(value) || value <= 0) throw new ApiError(400);
    return value;
  }

  /**
   * Check that the visitor typed `word` to confirm an irreversible action, ignoring case.
   * A mismatch fails like an API validation error, so the form shows it.
   */
  confirm(word: string): void {
    if (this.text("confirm_text").toLocaleLowerCase() === word.toLocaleLowerCase()) return;
    const detail = m.settingsTypeMismatch({ word });
    throw new ApiError(422, {
      title: detail,
      status: 422,
      detail,
      code: "VALIDATION_ERROR",
      context: { fields: [{ field: "confirm_text", code: "invalid_value" }] },
    });
  }

  /** A required text field. A missing one is a malformed form, answered with a 400. */
  required(name: string): string {
    const value = this.text(name);
    if (value === "") throw new ApiError(400);
    return value;
  }
}

/** A finished write: the notice to show (`done`) and the part of the page to return to. */
type Saved<Done extends string> = { done: Done; fragment: string };

/** A write whose result the page shows in the POST response, such as a secret shown once. */
type Shown<Value> = { shown: Value };

/** Why a form failed, shown beside it when the page renders again. */
type SettingsFailure = {
  intent: string;
  message: string;
  /** The API's error code, such as `RECENT_SIGN_IN_REQUIRED`. */
  code: string | null;
  /** Messages for the fields the API named, keyed by its field id. */
  fields: Record<string, string>;
  /** What the visitor typed, so the form can show it again. */
  form: SettingsForm;
};

type Handler<Done extends string, Value> = (
  form: SettingsForm,
) => Promise<Saved<Done> | Shown<Value> | Response>;

type Outcome<Value> = {
  failure: SettingsFailure | null;
  shown: { intent: string; value: Value } | null;
};

/**
 * Answer a settings page's POST. Each form names its action in an `intent` field, which picks
 * the handler. A handler that returns `Saved` redirects back to the page with `done`; one that
 * returns `Shown` lets the page render its result, so a secret never lands in a URL. A handler
 * may also answer with its own `Response`, such as a redirect to another site.
 *
 * Islands send the same forms with `Accept: application/json` to save in place: they get 204,
 * or the failure's message as JSON, and never a page. A signed-out visitor and a malformed form
 * are thrown for middleware to render; any other API failure comes back to the page.
 */
export async function handleSettingsPost<Done extends string, Value = never>(
  context: Context,
  section: string,
  handlers: Record<string, Handler<Done, Value>>,
): Promise<Response | Outcome<Value>> {
  if (context.request.method !== "POST") return { failure: null, shown: null };
  const headers = writeHeaders(context);
  if (headers === undefined) throw new ApiError(403);
  const form = new SettingsForm(await context.request.formData(), headers);
  const intent = form.text("intent");
  const handler = Object.hasOwn(handlers, intent) ? handlers[intent] : undefined;
  if (handler === undefined) throw new ApiError(400);
  const inPlace = context.request.headers.get("Accept") === "application/json";
  try {
    const result = await handler(form);
    if (result instanceof Response) return result;
    if ("shown" in result) return { failure: null, shown: { intent, value: result.shown } };
    if (inPlace) return new Response(null, { status: 204 });
    const back = settingRoute({ section }).href({
      query: { done: result.done },
      fragment: result.fragment,
    });
    return context.redirect(back, 303);
  } catch (caught) {
    const error = ApiError.from(caught);
    // A 400 without a problem is this site rejecting a malformed form, not the API.
    if (error.status === 401 || (error.status === 400 && error.problem === undefined)) throw error;
    const message = errorMessage(error);
    if (inPlace) return Response.json({ message }, { status: error.status });
    context.response.status = error.status;
    const fields = Object.fromEntries(error.fieldErrors.map((issue) => [issue.field, message]));
    const code = error.problem?.code ?? null;
    return { failure: { intent, message, code, fields, form }, shown: null };
  }
}

/** Sign in again and come back to `back`, for actions that need a recent sign-in. */
export function reauthHref(back: string): string {
  return signInRoute.href({ query: { reauth: "1", redirect_to: back } });
}

/** Whether the browser signed in recently enough for merging and deleting, which need ten minutes. */
export function signedInRecently(context: Pick<Context, "locals">): boolean {
  const at = context.locals.session?.signed_in_at;
  // A minute of slack, so the page does not offer an action the API refuses moments later.
  return at != null && Date.now() - Date.parse(at) < 9 * 60_000;
}
