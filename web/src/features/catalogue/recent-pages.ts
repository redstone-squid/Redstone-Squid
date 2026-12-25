/** The builds and records opened most recently in this browser, newest first, for the header search. */

const STORAGE_KEY = "recent";
const LIMIT = 8;

type RecentPage = { href: string; label: string };

export function recentPages(): RecentPage[] {
  try {
    const pages = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "[]") as RecentPage[];
    return pages.filter(({ href }) => href !== location.pathname);
  } catch {
    return [];
  }
}

/** Remember the current page if it is a public build or record. */
export function rememberPage(): void {
  if (!/\/(?:builds\/\d+|records\/[^/]+\/\d[^/]*)$/.test(location.pathname)) return;
  // The share title is the page's own name, without the site's.
  const label = document.querySelector<HTMLMetaElement>('meta[property="og:title"]')?.content;
  if (label === undefined) return;
  const pages = [{ href: location.pathname, label }, ...recentPages()].slice(0, LIMIT);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(pages));
  } catch {
    // Blocked or full storage only costs the search's list.
  }
}
