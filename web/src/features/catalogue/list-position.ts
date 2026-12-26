/**
 * Keeps a visitor's place in a listing. A build, record or submission opened from a region
 * marked `data-list` links to the items on either side and back to the listing.
 *
 * The place belongs to the visit, not the tab: a link leaves it in session storage, the page it
 * opens moves it to its history entry (`public/list-position.js`), and Back, Forward and reload
 * find it there. Reaching the same item any other way shows no controls. Links to another
 * version of the item keep the place, as do links inside `data-same-item`.
 */

import { ITEM_LINKS } from "@/ui/lib/hotkeys";

const OPENING_KEY = "list";
const FOCUS_KEY = "list-focus";

/** One page of a listing. Addresses are a path and query on this site. */
type SavedList = {
  href: string;
  /** Items in reading order, without repeats such as a shared record's several cards. */
  items: string[];
  /** The first item's index in the whole listing, and its size, when the listing counts them. */
  start: number;
  total: number | null;
  previous: string | null;
  next: string | null;
};

/** `item` is the address the listing has for the open item, which may show another version. */
type Place = { list: SavedList; item: string };

/** Pages that show the controls. Search and collections also list tags and people. */
const ITEM_PAGE = /\/(?:builds\/\d+|records\/[^/]+\/\d[^/]*|submissions\/[^/]+)$/;

function address(href: string, base = location.href): string {
  const url = new URL(href, base);
  return url.pathname + url.search;
}

/** Read the listing on `page`, which was loaded from `url`. Null when it has no items. */
function readList(page: Document, url: string): SavedList | null {
  const region = page.querySelector("[data-list]");
  if (region === null) return null;
  const items = new Set<string>();
  for (const link of region.querySelectorAll(ITEM_LINKS)) {
    const item = address(link.getAttribute("href") ?? "", url);
    if (ITEM_PAGE.test(item.split("?")[0] ?? "")) items.add(item);
  }
  if (items.size === 0) return null;
  const pages =
    region.querySelector<HTMLElement>("[data-pagination]") ??
    page.querySelector<HTMLElement>("[data-pagination]");
  const pageHref = (rel: "prev" | "next") => {
    const href = pages?.querySelector(`a[rel=${rel}]`)?.getAttribute("href");
    return href == null ? null : address(href, url);
  };
  const previous = pageHref("prev");
  const next = pageHref("next");
  const total = pages?.dataset.total;
  return {
    href: address(url),
    items: [...items],
    start: Number(pages?.dataset.start ?? 0),
    total:
      total === undefined
        ? previous === null && next === null
          ? items.size
          : null
        : Number(total),
    previous,
    next,
  };
}

/** The place this history entry was opened with. */
const currentPlace = () => (history.state as { place?: Place } | null)?.place ?? null;

function store(key: string, value: unknown): void {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Blocked or full storage only costs the controls or focus on the next page.
  }
}

/** Leave `place` for the page at `href`, which is about to open. */
const leavePlace = (href: string, place: Place) => {
  store(OPENING_KEY, { path: new URL(href, location.href).pathname, place });
};

const opensHere = (event: MouseEvent) =>
  event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey;

/** Focus the item the visitor returned from, when they came back through the controls. */
function restoreFocus(): void {
  try {
    const returning = JSON.parse(sessionStorage.getItem(FOCUS_KEY) ?? "null") as {
      href: string;
      item: string;
    } | null;
    sessionStorage.removeItem(FOCUS_KEY);
    if (returning?.href !== address(location.href)) return;
    [...document.querySelectorAll<HTMLAnchorElement>(`[data-list] :is(${ITEM_LINKS})`)]
      .find((link) => address(link.href) === returning.item)
      ?.focus();
  } catch {
    // Blocked storage leaves focus where the browser puts it.
  }
}

/** Pass the visitor's place to the pages they open, and return focus to the last item seen. */
export function rememberList(): void {
  document.addEventListener("click", (event) => {
    if (event.defaultPrevented || !opensHere(event) || !(event.target instanceof Element)) return;
    const link = event.target.closest<HTMLAnchorElement>("a[href]");
    if (link === null) return;
    if (link.closest("[data-list]") !== null) {
      const list = readList(document, location.href);
      const item = address(link.href);
      if (list?.items.includes(item) === true) leavePlace(item, { list, item });
      return;
    }
    const place = currentPlace();
    if (
      place !== null &&
      link.closest("[data-list-position]") === null &&
      (link.closest("[data-same-item]") !== null ||
        new URL(link.href).pathname === location.pathname)
    )
      leavePlace(link.href, place);
  });

  // A jump within the page adds a history entry without the place.
  let place = currentPlace();
  window.addEventListener("hashchange", () => {
    if (currentPlace() === null && place !== null)
      history.replaceState({ ...(history.state as object | null), place }, "");
    place = currentPlace();
  });

  restoreFocus();
  // Going back can restore the listing as it was, without running its scripts again.
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) restoreFocus();
  });
}

/** How far back the visitor's latest visit to `href` is in history, or null when unknown. */
function stepsBackTo(href: string): number | null {
  const { navigation } = window as { navigation?: Navigation };
  const current = navigation?.currentEntry?.index ?? 0;
  const visit = navigation
    ?.entries()
    .slice(0, current)
    .findLast(({ url }) => url !== null && address(url) === href);
  return visit === undefined ? null : current - visit.index;
}

/** The listing's next or previous page, or null when it can't be loaded. */
async function loadList(href: string): Promise<SavedList | null> {
  try {
    const response = await fetch(href);
    if (!response.ok) return null;
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    return readList(page, response.url);
  } catch {
    return null;
  }
}

/** Fill in the controls when this page was opened from a listing. */
export function showPosition(controls: HTMLElement): void {
  const place = currentPlace();
  if (place === null) return;
  const { list } = place;
  const index = list.items.indexOf(place.item);

  const count = controls.querySelector<HTMLElement>("[data-list-count]");
  if (count !== null && list.total !== null) {
    count.textContent = (count.dataset.listCount ?? "")
      .replace("%1", String(list.start + index + 1))
      .replace("%2", String(list.total));
  }

  // Up now means the listing rather than the parent breadcrumb.
  controls.parentElement?.querySelector("ol [data-hotkey=u]")?.removeAttribute("data-hotkey");
  const back = controls.querySelector<HTMLAnchorElement>("[data-list-back]");
  if (back !== null) {
    back.href = list.href;
    back.addEventListener("click", (event) => {
      if (!opensHere(event)) return;
      store(FOCUS_KEY, { href: list.href, item: place.item });
      // Going back in history keeps the listing's scroll position and open filters.
      const steps = stepsBackTo(list.href);
      if (steps === null) return;
      event.preventDefault();
      history.go(-steps);
    });
  }

  for (const [rel, step, page] of [
    ["previous", -1, list.previous],
    ["next", 1, list.next],
  ] as const) {
    const link = controls.querySelector<HTMLAnchorElement>(`[data-list-${rel}]`);
    const item = list.items[index + step];
    const href = item ?? page;
    if (link === null || href === null) continue;
    // Past either end the link opens that page of results until its nearest item is known.
    let opens: Place | null = item === undefined ? null : { list, item };
    link.href = href;
    for (const name of ["role", "aria-disabled", "data-disabled"]) link.removeAttribute(name);
    link.addEventListener("click", (event) => {
      if (opens !== null && opensHere(event)) leavePlace(opens.item, opens);
    });
    if (item !== undefined) continue;
    void loadList(href).then((neighbour) => {
      const nearest = neighbour?.items.at(step === 1 ? 0 : -1);
      if (neighbour === null || nearest === undefined) return;
      opens = { list: neighbour, item: nearest };
      link.href = nearest;
    });
  }
}
