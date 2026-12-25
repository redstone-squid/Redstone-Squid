/** What a page answered a form posted for JSON. */
export type FormAnswer = {
  status: number;
  /** An expired session redirects to sign-in instead of answering. */
  signedOut: boolean;
  /** Why the page refused, when it said. */
  message: string | null;
};

/**
 * Post a form to its action and read the answer: no content, or a failure's message as JSON.
 * Rejects when the connection fails. Page scripts that carry no message catalogue use this
 * directly; islands use `postInPlace`, which words every failure.
 */
export async function postForm(form: HTMLFormElement): Promise<FormAnswer> {
  // Read the attribute: a field named "action" shadows `form.action`.
  const response = await fetch(new URL(form.getAttribute("action") ?? "", location.href), {
    method: "POST",
    body: new FormData(form),
    headers: { Accept: "application/json" },
  });
  const { status, redirected: signedOut } = response;
  if (response.ok || signedOut) return { status, signedOut, message: null };
  const body: unknown = await response.json().catch(() => null);
  const message =
    typeof body === "object" && body !== null && "message" in body ? body.message : null;
  return { status, signedOut, message: typeof message === "string" ? message : null };
}
