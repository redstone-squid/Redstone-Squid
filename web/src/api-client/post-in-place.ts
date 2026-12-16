import * as m from "@/locales/messages.gen";

/**
 * Post a form to its action without leaving the page. The page answers with 204, or with the
 * failure's message as JSON, so this throws an `Error` whose message is ready to show.
 */
export async function postInPlace(form: HTMLFormElement): Promise<void> {
  let response: Response;
  try {
    // Read the attribute: a field named "action" shadows `form.action`.
    response = await fetch(new URL(form.getAttribute("action") ?? "", location.href), {
      method: "POST",
      body: new FormData(form),
      headers: { Accept: "application/json" },
    });
  } catch {
    throw new Error(m.errorOffline());
  }
  if (response.ok) return;
  const body: unknown = await response.json().catch(() => null);
  const message =
    typeof body === "object" && body !== null && "message" in body ? body.message : null;
  throw new Error(typeof message === "string" ? message : m.errorGeneric());
}
