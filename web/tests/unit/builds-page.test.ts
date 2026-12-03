import { describe, expect, it } from "vitest";
import { buildsQuery, buildsSearchQuery, readBuildsState } from "@/features/catalogue/builds-route";

describe("builds page state", () => {
  it("falls back to every build, newest first, for missing or unknown query values", () => {
    expect(
      readBuildsState(new URLSearchParams("kind=lamp&sort=x&opening=3x3&tag=&tag=flush")),
    ).toEqual({ kind: null, opening: "", tags: ["flush"], sort: "newest" });
  });

  it("asks the API for the kind's category, door opening, and tags", () => {
    const state = readBuildsState(
      new URLSearchParams("kind=door&opening=nxn&tag=flush&sort=fastest_open"),
    );
    expect(buildsQuery(state)).toMatchObject({
      category: ["Door"],
      opening: "nxn",
      tag_slug: ["flush"],
      sort: "fastest_open",
    });
  });

  // "Search these" must not broaden the listing: search takes only exact openings, and
  // matches tags by name rather than slug.
  it("writes the filters as search clauses only when search can say all of them", () => {
    const state = readBuildsState(new URLSearchParams("kind=door&opening=3x2x4&tag=flush"));
    expect(buildsSearchQuery(state, { flush: "Flush" })).toBe(
      'kind:door door_width:3 door_height:2 door_depth:4 tag:"Flush"',
    );
    expect(
      buildsSearchQuery(readBuildsState(new URLSearchParams("kind=door&opening=wide")), {}),
    ).toBeNull();
  });
});
