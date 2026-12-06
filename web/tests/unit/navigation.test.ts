import { describe, expect, expectTypeOf, it } from "vitest";
import { defineDynamicRoute, defineRoute } from "@/navigation/route";
import { integer, oneOf, repeated, text, trimmedText } from "@/navigation/query";
import { recordDetailRoute, recordsRoute, scopeHref } from "@/features/catalogue/records-route";

const listing = defineRoute("/search", {
  q: trimmedText,
  order: oneOf(["recent", "name"]),
  page: integer,
  tag: repeated,
});
const credit = defineDynamicRoute("/credits/:name", { owner: text });
const source = new URL("https://example.test/zh-cn/search?q=door&tag=a&tag=b&page=3#results");

describe("navigation", () => {
  it("types path parameters and query writes from the destination declaration", () => {
    expectTypeOf(credit).parameter(0).toEqualTypeOf<{ name: string | number }>();
    expectTypeOf(listing.href).parameter(0).extract<{ query?: object }>().toHaveProperty("query");
    expectTypeOf<NonNullable<Parameters<typeof listing.href>[0]>["query"]>()
      .toHaveProperty("order")
      .toEqualTypeOf<"recent" | "name" | null | undefined>();
  });

  it("encodes path segments, query fields and fragments once and applies the locale", () => {
    const href = credit({ name: "雪/%" }).href(
      { query: { owner: "a+b / c" }, fragment: "by name" },
      { locale: "zh-CN" },
    );
    expect(href).toBe("/zh-cn/credits/%E9%9B%AA%2F%25?owner=a%2Bb+%2F+c#by%20name");
  });

  it("reads scalar and repeated values using their declared parsers", () => {
    expect(
      listing.read(new URLSearchParams("q=+door+&q=piston&order=other&page=1.5&tag=a&tag=&tag=b")),
    ).toEqual({ q: "door", order: undefined, page: undefined, tag: ["a", "b"] });
  });

  it("keeps current form state, repeated entries and locale when removing a filter", () => {
    const nav = listing.at(source, { locale: "zh-CN" });
    expect(nav.update({ tag: ["c", "d"], page: null })).toBe(
      "/zh-cn/search?q=door&tag=c&tag=d#results",
    );
    expect(nav.form(["q"], { page: null })).toEqual({
      action: "/zh-cn/search",
      hidden: [
        ["tag", "a"],
        ["tag", "b"],
      ],
      resetHref: "/zh-cn/search?tag=a&tag=b#results",
    });
    expect(source.search).toBe("?q=door&tag=a&tag=b&page=3");
  });

  it("transfers only the requested query entries when a destination declares a subset", () => {
    expect(listing.from(source, { keep: ["tag"] }, { locale: "en" })).toBe("/search?tag=a&tag=b");
  });

  it("lets a matching destination project context and an explicit choice clear it", () => {
    const current = recordsRoute("Java").at(source, {
      locale: "en",
      recordScope: { edition: "Java", scope: "up_to_date" },
    });
    expect(current.link(recordDetailRoute("Java", 7))).toBe("/records/java/7?version=up_to_date");
    expect(current.link(recordDetailRoute("Java", 7), { query: { version: null } })).toBe(
      "/records/java/7",
    );
    expect(current.link(recordDetailRoute("Bedrock", 7))).toBe("/records/bedrock/7");
    expect(current.link(listing)).toBe("/search");
  });

  it("keeps repeated filters and clears the page when switching scopes", () => {
    const url = new URL("https://example.test/records/java?tag=a&tag=b&page=3&scope=5");
    expect(scopeHref(url, "Bedrock", "all_time")).toBe("/records/bedrock?tag=a&tag=b");
  });
});
