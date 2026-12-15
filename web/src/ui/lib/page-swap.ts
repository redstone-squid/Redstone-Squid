/**
 * Show another URL of the current page without a full load: fetch it, replace each element
 * marked `data-swap="name"` with the new page's element of that name, and record the URL in
 * history. Everything else, such as an island with an open panel and its focus, stays as it
 * is, so mark every region whose content depends on the URL. Regions are `aria-busy` while
 * the page loads.
 *
 * After the first swap, Back and Forward within the page swap too. A failed request, or a page
 * whose regions don't match, loads the URL normally. Listeners of `PAGE_SWAP` on `window`
 * receive the new URL and document after each swap.
 */

export const PAGE_SWAP = "page-swap";
export type PageSwapDetail = { url: URL; document: Document };

let pending: AbortController | undefined;
let committedGroup: symbol | undefined;
let shown: string | undefined;

/** Discard an in-flight response when the user has already edited the next query. */
export function cancelPageSwap(): void {
  pending?.abort();
}

/** Only successful swaps in the same group share a history entry. */
export async function swapPage(url: URL, group?: symbol | "popstate"): Promise<void> {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  const regions = [...document.querySelectorAll<HTMLElement>("[data-swap]")];
  for (const region of regions) region.setAttribute("aria-busy", "true");
  try {
    const response = await fetch(url, { signal: request.signal });
    const next = new DOMParser().parseFromString(await response.text(), "text/html");
    if (request.signal.aborted) return;
    const swaps = regions.map((region) => ({
      region,
      replacement: next.querySelector(`[data-swap="${region.dataset.swap ?? ""}"]`),
    }));
    if (swaps.some(({ replacement }) => replacement === null)) {
      throw new Error("The page has different regions.");
    }
    // A redirect, such as one dropping blank fields, lands on the page's canonical address.
    const landed = new URL(response.url);
    landed.hash = url.hash;
    if (group !== "popstate" && landed.href !== location.href) {
      if (group !== undefined && group === committedGroup)
        history.replaceState(history.state, "", landed);
      else history.pushState(history.state, "", landed);
      committedGroup = group;
    }
    shown = location.href;
    for (const { region, replacement } of swaps) {
      if (replacement !== null) region.replaceWith(document.adoptNode(replacement));
    }
    document.title = next.title;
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

/**
 * Replace the region marked `data-swap="name"` with the same region of `url`, usually a
 * partial page, without touching history. Returns the new region, or null when the request
 * fails or lacks the region, which leaves the current one in place. Abort with `signal` when
 * a newer refresh supersedes this one.
 */
export async function swapRegion(
  url: string,
  name: string,
  signal?: AbortSignal,
): Promise<HTMLElement | null> {
  const region = document.querySelector<HTMLElement>(`[data-swap="${name}"]`);
  if (!region) return null;
  region.setAttribute("aria-busy", "true");
  try {
    const response = await fetch(url, { signal });
    if (!response.ok) return null;
    const next = new DOMParser().parseFromString(await response.text(), "text/html");
    const replacement = next.querySelector<HTMLElement>(`[data-swap="${name}"]`);
    if (replacement === null || signal?.aborted) return null;
    region.replaceWith(document.adoptNode(replacement));
    return replacement;
  } catch (error) {
    if (!signal?.aborted) console.warn(`Keeping the ${name} region:`, error);
    return null;
  } finally {
    region.removeAttribute("aria-busy");
  }
}

// Islands render on the server too, where there is no history to follow.
if (!import.meta.env.SSR)
  addEventListener("popstate", () => {
    // Only a page that has swapped needs to; a hash change keeps the same content.
    committedGroup = undefined;
    cancelPageSwap();
    if (shown === undefined) return;
    const url = new URL(location.href);
    const before = new URL(shown);
    if (url.pathname === before.pathname && url.search === before.search) return;
    void swapPage(url, "popstate");
  });
