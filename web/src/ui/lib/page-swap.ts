/**
 * Show another URL of the current page without a full load: fetch it, replace each element
 * marked `data-swap="name"` with the new page's element of that name, and record the URL in
 * history. Everything else, such as an island with an open panel and its focus, stays as it
 * is, so mark every region whose content depends on the URL. Regions are `aria-busy` while
 * the page loads.
 *
 * Back and Forward between swapped URLs swap too, also after a reload or a visit elsewhere,
 * since each such history entry is marked. A failed request, or a page whose regions
 * don't match, loads the URL normally. Listeners of `PAGE_SWAP` on `window` receive the new
 * URL and document after each swap.
 */

export const PAGE_SWAP = "page-swap";
export type PageSwapDetail = { url: URL; document: Document };

let pending: AbortController | undefined;
let committedGroup: symbol | undefined;
/** The address whose content is on the page. Islands render on the server too, without one. */
let shown = "";

/** What a swap adds to `history.state` on the entry it leaves and the one it reaches. */
type SwapState = { swapped?: boolean } | null;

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
      const state = { ...(history.state as SwapState), swapped: true };
      if (group === undefined || group !== committedGroup) {
        history.replaceState(state, "");
        history.pushState(state, "", landed);
      } else history.replaceState(state, "", landed);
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
    cancelPageSwap();
    followHistory();
  });
}
