/**
 * Show another URL of the current page without a full load: fetch it, replace each element
 * marked `data-swap="name"` with the new page's element of that name, and record the URL in
 * history. Everything else, such as an island with an open panel and its focus, stays as it
 * is, so mark every region whose content depends on the URL. A page that marks none is replaced
 * whole. Regions are `aria-busy` while the page loads.
 *
 * Back and Forward between swapped URLs swap too, also after a reload or a visit elsewhere,
 * since each such history entry is marked. A failed request, or a page whose regions
 * don't match, loads the URL normally. Listeners of `PAGE_SWAP` on `window` receive the new
 * URL and document after each swap.
 */

import { holdEdits } from "./unsaved";

export const PAGE_SWAP = "page-swap";
export type PageSwapDetail = { url: URL; document: Document };

let pending: AbortController | undefined;
let committedGroup: symbol | undefined;
/** The address whose content is on the page. Islands render on the server too, without one. */
let shown = "";

/** What a swap adds to `history.state` on the entry it leaves and the one it reaches. */
type SwapState = { swapped?: boolean } | null;
type Region = { region: Element; replacement: Element };

/** Only successful swaps in the same group share a history entry. */
export async function swapPage(url: URL, group?: symbol | "popstate"): Promise<void> {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  const marked = [...document.querySelectorAll<HTMLElement>("[data-swap]")];
  const regions =
    marked.length > 0 ? marked : [...document.querySelectorAll<HTMLElement>("#main-content")];
  for (const region of regions) region.setAttribute("aria-busy", "true");
  try {
    const response = await fetch(url, { signal: request.signal });
    if (!response.ok)
      throw new Error(`Page request failed with status ${String(response.status)}.`);
    const next = new DOMParser().parseFromString(await response.text(), "text/html");
    if (request.signal.aborted) return;
    // A redirect, such as one dropping blank fields, lands on the page's canonical address.
    const landed = new URL(response.url);
    landed.hash = url.hash;
    if (landed.origin !== url.origin || landed.pathname !== url.pathname) {
      location.assign(url);
      return;
    }
    if (regions.length === 0) throw new Error("The page lacks a main region.");
    const swaps = marked.map((region) => {
      const replacement = next.querySelector(`[data-swap="${region.dataset.swap ?? ""}"]`);
      if (replacement === null) throw new Error("The page has different regions.");
      return { region, replacement };
    });
    if (marked.length === 0 && !next.querySelector("#main-content"))
      throw new Error("The response lacks a main region.");
    if (group !== "popstate" && landed.href !== location.href) {
      const state = { ...(history.state as SwapState), swapped: true };
      if (group === undefined || group !== committedGroup) {
        history.replaceState(state, "");
        history.pushState(state, "", landed);
      } else history.replaceState(state, "", landed);
      committedGroup = group;
    }
    const active = document.activeElement;
    const from = regions.some((region) => region.contains(active)) ? active : null;
    replacePage(next, from, swaps);
    window.dispatchEvent(
      new CustomEvent<PageSwapDetail>(PAGE_SWAP, { detail: { url: landed, document: next } }),
    );
  } catch (error) {
    if (request.signal.aborted) return;
    console.warn("Loading the page instead of swapping it:", error);
    location.assign(url);
  } finally {
    if (pending === request) {
      pending = undefined;
      for (const region of regions) region.removeAttribute("aria-busy");
    }
  }
}

/** Controls that act the same on two copies of a page, in page order. */
function counterparts(control: Element): HTMLElement[] {
  const describe = (element: Element) => {
    const field = element.matches("input:not([type=radio], [type=checkbox]), select, textarea");
    return JSON.stringify([
      element.localName,
      element.getAttribute("name"),
      ...(field
        ? []
        : [element.getAttribute("value"), element.ariaLabel ?? element.textContent.trim()]),
    ]);
  };
  const wanted = describe(control);
  return [
    ...document.querySelectorAll<HTMLElement>(
      "main :is(a[href], button, input, select, textarea, summary)",
    ),
  ].filter((element) => describe(element) === wanted);
}

const inlineScripts = (page: Document) =>
  new Set(
    [...page.querySelectorAll("body script:not([src], [type])")].map(
      (script) => script.textContent,
    ),
  );

/**
 * Replace the requested regions, defaulting to the header and main content. The scroll
 * position and unsaved edits in other forms stay. Focus moves from `from` to the same control,
 * to its neighbour when it is gone, or to the page's heading. Returns the element focused.
 * Scripts that prepare the content run again on `astro:after-swap`, which also unmounts the old
 * islands.
 */
export function replacePage(
  next: Document,
  from: Element | null,
  swaps: Region[] = [],
): HTMLElement | null {
  const index = from === null ? -1 : counterparts(from).indexOf(from as HTMLElement);
  const restoreEdits = holdEdits();
  if (swaps.length > 0) {
    for (const { region, replacement } of swaps)
      region.replaceWith(document.adoptNode(replacement));
  } else {
    const scripts = inlineScripts(next).difference(inlineScripts(document));
    for (const selector of ["body > header", "#main-content"]) {
      const replacement = next.querySelector(selector);
      if (replacement === null) continue;
      document.querySelector(selector)?.replaceWith(document.adoptNode(replacement));
    }
    // Parsed scripts don't run. Astro's start islands of a kind the page didn't have before.
    for (const text of scripts) {
      const script = document.createElement("script");
      script.textContent = text;
      document.body.append(script);
    }
  }
  restoreEdits();
  document.title = next.title;
  shown = location.href;
  document.dispatchEvent(new Event("astro:after-swap"));
  if (from === null || from === document.body) return null;
  const same = index === -1 ? [] : counterparts(from);
  const target =
    same[index] ?? same.at(-1) ?? document.querySelector<HTMLElement>("#main-content h1");
  target?.focus({ preventScroll: true });
  return target;
}

const refreshing = new WeakMap<Element, AbortSignal>();

/**
 * Replace the region marked `data-part="name"` with the same region of `url`, usually a
 * partial page, without touching history. Returns the new region, or null when the request
 * fails or lacks the region, which leaves the current one in place. `swapPage` ignores such parts. Abort with `signal` when
 * a newer refresh supersedes this one.
 */
export async function swapPart(
  url: string,
  name: string,
  signal: AbortSignal,
): Promise<HTMLElement | null> {
  const region = document.querySelector<HTMLElement>(`[data-part="${name}"]`);
  if (!region) return null;
  refreshing.set(region, signal);
  region.setAttribute("aria-busy", "true");
  try {
    const response = await fetch(url, { signal });
    if (!response.ok) return null;
    const next = new DOMParser().parseFromString(await response.text(), "text/html");
    const replacement = next.querySelector<HTMLElement>(`[data-part="${name}"]`);
    if (
      replacement === null ||
      signal.aborted ||
      refreshing.get(region) !== signal ||
      !region.isConnected
    )
      return null;
    region.replaceWith(document.adoptNode(replacement));
    document.dispatchEvent(new Event("astro:after-swap"));
    return replacement;
  } catch (error) {
    if (!signal.aborted) console.warn(`Keeping the ${name} region:`, error);
    return null;
  } finally {
    if (refreshing.get(region) === signal) {
      refreshing.delete(region);
      region.removeAttribute("aria-busy");
    }
  }
}

/** Bring the page's content to the address Back or Forward reached. */
function followHistory(): void {
  if ((history.state as SwapState)?.swapped !== true) return;
  const url = new URL(location.href);
  const before = new URL(shown);
  // A hash change keeps the same content.
  if (url.pathname === before.pathname && url.search === before.search) return;
  void swapPage(url, "popstate");
}

if (!import.meta.env.SSR) {
  // Back may have changed the address before this script loaded, so ask what the document was
  // loaded from.
  shown = performance.getEntriesByType("navigation")[0]?.name ?? location.href;
  followHistory();
  addEventListener("popstate", () => {
    committedGroup = undefined;
    pending?.abort();
    followHistory();
  });
}
