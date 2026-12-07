import * as m from "@/locales/messages.gen";

/**
 * Post a settings form to its own page without leaving it. The page answers with 204, or with
 * the failure's message as JSON (see `handleSettingsPost`), so this throws an `Error` whose
 * message is ready to show.
 */
export async function saveInPlace(form: HTMLFormElement): Promise<void> {
  let response: Response;
  try {
    response = await fetch(form.action, {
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
