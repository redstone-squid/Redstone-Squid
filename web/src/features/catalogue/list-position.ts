/**
 * Keeps a visitor's place in a listing. Opening a build, record or submission from a region
 * marked `data-list` saves that page of results for the tab, and the page it opens links to the
 * items on either side and back to the listing. `public/list-position.js` reads the same entry.
 */

import { ITEM_LINKS } from "@/ui/lib/hotkeys";

const STORAGE_KEY = "list";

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
  /** The item to focus when the visitor returns to this listing. */
  focus?: string;
};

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

function savedList(): SavedList | null {
  try {
    return JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? "null") as SavedList | null;
  } catch {
    return null;
  }
}

function save(list: SavedList): void {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(list));
  } catch {
    // Blocked or full storage only costs the controls on the next page.
  }
}

const opensHere = (event: MouseEvent) =>
  event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey;

/** Save this page's listing when one of its items opens, and return focus to the last one seen. */
export function rememberList(): void {
  document.addEventListener("click", (event) => {
    if (!opensHere(event) || !(event.target instanceof Element)) return;
    const link = event.target.closest<HTMLAnchorElement>("[data-list] a[href]");
    if (link === null) return;
    const list = readList(document, location.href);
    if (list?.items.includes(address(link.href)) === true) save(list);
  });

  const { focus, ...list } = savedList() ?? { href: "" };
  if (focus === undefined || list.href !== address(location.href)) return;
  save(list as SavedList);
  const last = [...document.querySelectorAll<HTMLAnchorElement>(`[data-list] :is(${ITEM_LINKS})`)];
  last.find((link) => address(link.href) === focus)?.focus();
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

/** Fill in the controls when this page is in the saved listing. */
export function showPosition(controls: HTMLElement): void {
  const list = savedList();
  if (list === null) return;
  const here = address(location.href);
  // A form's outcome or another version changes the query, not the item.
  const exact = list.items.indexOf(here);
  const index =
    exact === -1 ? list.items.findIndex((item) => item.split("?")[0] === location.pathname) : exact;
  if (index === -1) return;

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
      // Going back in history keeps the listing's scroll position and open filters.
      const { navigation } = window as { navigation?: Navigation };
      const before = navigation?.entries()[(navigation.currentEntry?.index ?? 0) - 1]?.url;
      if (before != null && address(before) === list.href) {
        event.preventDefault();
        history.back();
      } else save({ ...list, focus: list.items[index] });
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
    let opens = list;
    link.href = href;
    for (const name of ["role", "aria-disabled", "data-disabled"]) link.removeAttribute(name);
    link.addEventListener("click", (event) => {
      if (opensHere(event)) save(opens);
    });
    if (item !== undefined) continue;
    void loadList(href).then((neighbour) => {
      const nearest = neighbour?.items.at(step === 1 ? 0 : -1);
      if (neighbour === null || nearest === undefined) return;
      opens = neighbour;
      link.href = nearest;
    });
  }
}
