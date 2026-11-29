import { describe, expect, it } from "vitest";
import { buildsQuery, buildsSearchQuery, readBuildsState } from "@/features/catalogue/builds-route";
import { ANY_DOOR_SIZE } from "@/features/catalogue/door-size";

describe("builds page state", () => {
  it("falls back to every build, newest first, for missing or unknown query values", () => {
    expect(
      readBuildsState(new URLSearchParams("kind=lamp&sort=x&min_width=3&tag=&tag=flush")),
    ).toEqual({ kind: null, size: ANY_DOOR_SIZE, tags: ["flush"], sort: "newest" });
  });

  it("asks the API for the kind's category, door bounds, and tags", () => {
    const state = readBuildsState(
      new URLSearchParams("kind=door&min_width=3&max_width=3&tag=flush&sort=fastest_open"),
    );
    expect(buildsQuery(state)).toMatchObject({
      category: ["Door"],
      door_width_min: 3,
      door_width_max: 3,
      tag_slug: ["flush"],
      sort: "fastest_open",
    });
  });

  // "Search these" must not broaden the listing: search has no shape field, and matches
  // tags by name rather than slug.
  it("writes the filters as search clauses only when search can say all of them", () => {
    const state = readBuildsState(
      new URLSearchParams("kind=door&min_width=3&max_width=3&min_height=2&max_depth=4&tag=flush"),
    );
    expect(buildsSearchQuery(state, { flush: "Flush" })).toBe(
      'kind:door door_width:3 door_height:>=2 door_depth:<=4 tag:"Flush"',
    );
    expect(
      buildsSearchQuery(readBuildsState(new URLSearchParams("kind=door&shape=wide")), {}),
    ).toBeNull();
  });
});
