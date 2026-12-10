import { describe, expect, it } from "vitest";
import { buildsQuery, buildsSearchQuery, readBuildsState } from "@/features/catalogue/builds-route";

describe("builds page state", () => {
  it("falls back to every build, newest first, for missing or unknown query values", () => {
    expect(
      readBuildsState(new URLSearchParams("kind=lamp&sort=x&opening=3x3&tag=&tag=flush")),
    ).toMatchObject({ kind: null, opening: "", tags: ["flush"], sort: "newest" });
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

  it("combines the door controls and search in one listing query", () => {
    const state = readBuildsState(
      new URLSearchParams(
        "kind=door&q=piston&edition=Bedrock&version=27&opening=nxn&door_type=Trapdoor&pattern=full&pattern_match=exact&creator=42&creator_match=all&restriction_match=exact&width_max=6&closing_time_min=0",
      ),
    );
    expect(buildsQuery(state)).toMatchObject({
      category: ["Door"],
      q: "piston",
      edition: "Bedrock",
      version_id: [27],
      opening: "nxn",
      door_orientation: ["Trapdoor"],
      pattern_slug: ["full"],
      pattern_match: "exact",
      creator_name_id: [42],
      creator_match: "all",
      restriction_match: "exact",
      width_max: 6,
      closing_time_min: 0,
    });
    expect(buildsSearchQuery(state, {})).toBeNull();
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
