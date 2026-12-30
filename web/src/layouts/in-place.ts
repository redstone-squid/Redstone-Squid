/**
 * Posts forms and shows their outcome without leaving the page. Pages answer a POST as they
 * would without JavaScript: a redirect after a success, or the page again with an error or a
 * result. `navigation.ts` sends every form that posts to its own page here.
 */

import { IN_PLACE_HEADER, LANDING_HEADER } from "@/navigation/in-place";
import { announce } from "@/ui/feedback/announcer";
import { showToast } from "@/ui/feedback/toast";
import { isThisPage } from "@/ui/lib/navigation";
import { replacePage } from "@/ui/lib/page-swap";
import { markAnswered } from "@/ui/lib/unsaved";

const isHtml = (response: Response) =>
  response.headers.get("Content-Type")?.startsWith("text/html") === true;

export async function readPage(response: Response): Promise<Document> {
  return new DOMParser().parseFromString(await response.text(), "text/html");
}

/**
 * Post `form` and return where it redirects, or the page it answered with. Throws when the
 * answer is neither, as when the connection fails.
 */
export async function send(
  form: HTMLFormElement,
  submitter: HTMLElement | null,
): Promise<{ landing: URL } | { page: Document }> {
  submitter?.setAttribute("aria-busy", "true");
  try {
    // Read the attribute: a field named "action" shadows `form.action`.
    const action = new URL(form.getAttribute("action") ?? "", location.href);
    const response = await fetch(action, {
      method: "POST",
      body: new FormData(form, submitter),
      headers: { [IN_PLACE_HEADER]: "1" },
    });
    const landing = response.headers.get(LANDING_HEADER);
    if (landing !== null) return { landing: new URL(landing, action) };
    if (!isHtml(response)) throw new Error(`Unexpected answer: ${String(response.status)}`);
    return { page: await readPage(response) };
  } finally {
    submitter?.removeAttribute("aria-busy");
  }
}

/**
 * Show this page as it is now at `url`, keeping the scroll position. Returns the control that
 * took over `from`'s focus. An address that turns out to be another page opens normally.
 */
export async function refresh(url: URL, from: Element | null): Promise<HTMLElement | null> {
  try {
    const response = await fetch(url);
    const landed = new URL(response.url);
    landed.hash = url.hash;
    if (isThisPage(landed) && isHtml(response)) {
      const page = await readPage(response);
      history.replaceState(history.state, "", landed);
      const focused = replacePage(page, from);
      reportSuccess();
      return focused;
    }
  } catch (error) {
    console.warn("Loading the page instead of refreshing it:", error);
  }
  location.assign(url);
  return null;
}

/** Make a form's success known even when the notice is above what the visitor is looking at. */
function reportSuccess(): void {
  const notice = document.querySelector("main [data-notice=success]");
  if (notice === null) return;
  // A hydrated `FlashNotice` announces itself.
  if (notice.closest("astro-island") === null) announce(notice.textContent.trim());
  const { top, bottom } = notice.getBoundingClientRect();
  if (bottom <= 0 || top >= innerHeight) showToast(notice);
}

let posting = false;
addEventListener("pageshow", () => {
  posting = false;
});

export async function submitInPlace(
  form: HTMLFormElement,
  submitter: HTMLElement | null,
): Promise<void> {
  // The answer replaces the page, so a second press meanwhile would act on stale content.
  if (posting) return;
  posting = true;
  document.querySelector("[data-post-error]")?.remove();
  const from = submitter ?? document.activeElement;
  let reply;
  try {
    reply = await send(form, submitter);
  } catch {
    const error = document.createElement("p");
    error.role = "alert";
    error.dataset.postError = "";
    error.className = "text-sm text-danger";
    error.textContent = document.body.dataset.postFailed ?? "";
    form.after(error);
    // Forms wait for the page to leave. Tell them it stays, as when Back restores it.
    dispatchEvent(new Event("pageshow"));
    return;
  }
  markAnswered(form);
  if ("landing" in reply) {
    if (!isThisPage(reply.landing)) {
      // Stay busy until the next page takes over.
      location.assign(reply.landing);
      return;
    }
    await refresh(reply.landing, from);
  } else {
    replacePage(reply.page, from);
    document.querySelector("main [data-notice=danger]")?.scrollIntoView({ block: "nearest" });
  }
  posting = false;
}
