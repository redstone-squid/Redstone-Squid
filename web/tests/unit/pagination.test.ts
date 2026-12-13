import { describe, expect, it } from "vitest";
import * as m from "@/locales/messages.gen";
import { cursorLinks, pageHref, pageLinks, readPageAddress } from "@/server/pagination";

const params = (search: string) => new URLSearchParams(search);

describe("page addresses", () => {
  it("requests offset mode even on the first page", () => {
    expect(readPageAddress(params(""))).toEqual({ offset: 0, page_size: 20 });
    expect(readPageAddress(params("page=3")).offset).toBe(40);
    expect(readPageAddress(params("page=502")).offset).toBe(0);
  });

  it("links to an anchor, replacing the current address and keeping other parameters", () => {
    const url = new URL("https://catalogue.test/records?tag=a&tag=b&cursor=old&offset=5");
    expect(pageHref(url, { offset: 20, cursor: null })).toBe("/records?tag=a&tag=b&page=2");
  });

  it("uses the listing's page size for offsets and adjacent links", () => {
    const url = new URL("https://catalogue.test/records/java?tag=flush&page=2");
    const address = readPageAddress(url.searchParams, 10);
    expect(address).toEqual({ offset: 10, page_size: 10 });
    const listing = {
      total: 24,
      prev: { offset: 0, cursor: null },
      next: { offset: 20, cursor: null },
      items: Array.from({ length: 10 }),
    };
    const links = pageLinks(url, address, listing);
    expect(links.prevHref).toBe("/records/java?tag=flush");
    expect(links.nextHref).toBe("/records/java?tag=flush&page=3");
    expect(links.range).toBe(m.navPageRange({ first: 11, last: 20, total: 24 }));
    // Grouped pages say where they start and how many there are.
    const grouped = pageLinks(url, address, { ...listing, start: 8, pages: 2 });
    expect(grouped.range).toBe(m.navPageRange({ first: 9, last: 18, total: 24 }));
    expect(grouped.last?.page).toBe(2);
  });

  it("numbers the ends and the current page's neighbours, eliding the rest", () => {
    const url = new URL("https://catalogue.test/records?kind=door&page=6");
    const links = pageLinks(url, readPageAddress(url.searchParams), {
      total: 7556,
      prev: { offset: 80, cursor: null },
      next: { offset: 120, cursor: null },
      items: Array.from({ length: 20 }),
    });
    expect(links.pages.map((page) => page?.label ?? null)).toEqual([
      "1",
      null,
      "5",
      "6",
      "7",
      null,
      "378",
    ]);
    expect(links.pages.find((page) => page?.current === true)?.name).toBe(m.navPage({ page: 6 }));
    expect(links.last).toEqual({ page: 378, href: "/records?kind=door&page=378" });
    expect(links.range).toBe(m.navPageRange({ first: 101, last: 120, total: 7556 }));
    expect(links.prevHref).toBe("/records?kind=door&page=5");
  });

  it("shows a single skipped page instead of a gap, and stops where offsets end", () => {
    const third = pageLinks(
      new URL("https://catalogue.test/records?page=3"),
      readPageAddress(params("page=3")),
      {
        total: 100,
        prev: null,
        next: null,
        items: [],
      },
    );
    expect(third.pages.map((page) => page?.label ?? null)).toEqual(["1", "2", "3", "4", "5"]);
    const huge = pageLinks(new URL("https://catalogue.test/records"), readPageAddress(params("")), {
      total: 1_000_000,
      prev: null,
      next: null,
      items: [],
    });
    expect(huge.last?.page).toBe(501);
    const empty = pageLinks(
      new URL("https://catalogue.test/records"),
      readPageAddress(params("")),
      {
        total: 0,
        prev: null,
        next: null,
        items: [],
      },
    );
    expect(empty.last).toBeNull();
  });

  // Middleware rewrites /zh-cn/records to /records, so pages see the unprefixed URL.
  it("keeps the page's locale", () => {
    document.documentElement.lang = "zh-CN";
    const url = new URL("https://catalogue.test/records?cursor=old");
    expect(pageHref(url, { offset: 20, cursor: null })).toBe("/zh-cn/records?page=2");
  });
});

describe("cursor links", () => {
  it("follows the API's cursors, keeping the view and dropping a stale page number", () => {
    const url = new URL("https://catalogue.test/me/favourites?view=table&page=2&cursor=b");
    expect(
      cursorLinks(url, {
        prev: { cursor: "a", offset: null },
        next: { cursor: "c", offset: null },
      }),
    ).toEqual({
      prevHref: "/me/favourites?view=table&cursor=a",
      nextHref: "/me/favourites?view=table&cursor=c",
    });
    expect(cursorLinks(url, { prev: null, next: null })).toEqual({
      prevHref: null,
      nextHref: null,
    });
  });
});
