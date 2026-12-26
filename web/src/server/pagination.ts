import { integer } from "@/navigation/query";
import type { PageAnchor } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { RouteNavigation } from "@/navigation/route";

const defaultPageSize = 20;
/** A listing with at most this many pages links to every one. */
const everyPageLimit = 7;
/** The API's largest offset. */
const maxOffset = 10_000;

type PageAddress = { offset: number; page_size: number };

/** Explicit offset zero selects numbered pagination on the first API request. */
export function readPageAddress(params: URLSearchParams, pageSize = defaultPageSize): PageAddress {
  const page = integer(params, "page") ?? 1;
  const offset = (page - 1) * pageSize;
  return {
    offset: Number.isSafeInteger(page) && offset >= 0 && offset <= maxOffset ? offset : 0,
    page_size: pageSize,
  };
}

/** Keep filters and locale when following an offset-mode API anchor. */
export function pageHref(url: URL, anchor: PageAnchor, pageSize = defaultPageSize): string {
  return numberHref(url, (anchor.offset ?? 0) / pageSize + 1);
}

/** What a page reports once after a form, such as "Tag approved"; another page must not repeat it. */
const outcome = { done: null, failed: null, mapped: null, removed: null };
type PageQuery = { page: number; cursor: string; offset: number } & Record<
  keyof typeof outcome,
  string
>;

/** The parts of the address that a page number replaces. */
const replaced = { ...outcome, cursor: null, offset: null };

function numberHref(url: URL, page: number): string {
  const nav = new RouteNavigation<PageQuery>(url);
  return nav.update({ ...replaced, page: page === 1 ? null : page });
}

/**
 * Pagination for a listing whose total is exact: previous and next, numbered links, and the
 * form that jumps to a page. A long listing numbers the first and last pages and those beside
 * the current one. `null` marks skipped pages; a gap of one page shows that page instead.
 * `last` is the last page, or null for an empty listing, so a page past the end can link back
 * to it. A listing whose pages vary in size, such as grouped records, gives its `pages` and
 * the position its page `start`s at.
 */
export function pageLinks(
  url: URL,
  address: PageAddress,
  listing: {
    total: number;
    prev: PageAnchor | null;
    next: PageAnchor | null;
    start?: number | null;
    pages?: number | null;
  },
) {
  const { offset, page_size } = address;
  const current = offset / page_size + 1;
  const last = Math.min(
    listing.pages ?? Math.ceil(listing.total / page_size),
    Math.floor(maxOffset / page_size) + 1,
  );
  const wanted =
    last <= everyPageLimit
      ? Array.from({ length: last }, (_, index) => index + 1)
      : [1, current - 1, current, current + 1, last];
  const numbers = [...new Set(wanted)]
    .filter((page) => page >= 1 && page <= last)
    .toSorted((a, b) => a - b);
  const pages: ({ label: string; href: string; name: string; current: boolean } | null)[] = [];
  let shown = 0;
  for (const page of numbers) {
    if (page - shown === 2) pages.push(link(shown + 1));
    else if (page - shown > 2) pages.push(null);
    pages.push(link(page));
    shown = page;
  }
  return {
    last: last > 0 ? { page: last, href: numberHref(url, last) } : null,
    prevHref: listing.prev ? pageHref(url, listing.prev, page_size) : null,
    nextHref: listing.next ? pageHref(url, listing.next, page_size) : null,
    pages,
    jump: {
      ...new RouteNavigation<PageQuery>(url).form(["page"], replaced),
      page: current,
      last,
      label: m.navPageNumber({ last }),
      before: m.navPageBefore(),
      after: m.navPageAfter({ last }),
    },
    position: { start: listing.start ?? offset, total: listing.total },
  };

  function link(page: number) {
    return {
      label: String(page),
      href: numberHref(url, page),
      name: m.navPage({ page }),
      current: page === current,
    };
  }
}

/** Every item of a cursor listing, one page after another. */
export async function loadEveryPage<T>(
  loadPage: (cursor: string | undefined) => Promise<{ items: T[]; next: PageAnchor | null }>,
): Promise<T[]> {
  const items: T[] = [];
  let cursor: string | undefined;
  do {
    const page = await loadPage(cursor);
    items.push(...page.items);
    cursor = page.next?.cursor ?? undefined;
  } while (cursor !== undefined);
  return items;
}

/** Previous and next links for a cursor listing, keeping its other query fields. */
export function cursorLinks(
  url: URL,
  listing: { prev: PageAnchor | null; next: PageAnchor | null },
) {
  const nav = new RouteNavigation<PageQuery>(url);
  const href = (anchor: PageAnchor | null) =>
    anchor?.cursor == null ? null : nav.update({ ...outcome, cursor: anchor.cursor, page: null });
  return { prevHref: href(listing.prev), nextHref: href(listing.next) };
}
