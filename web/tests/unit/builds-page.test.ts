import { describe, expect, it } from "vitest";
import { buildsQuery, readBuildsState } from "@/features/catalogue/builds/builds-route";

describe("builds page state", () => {
  it("falls back to every build, newest first, for missing or unknown query values", () => {
    expect(
      readBuildsState(new URLSearchParams("kind=lamp&sort=x&opening=3x3&tag=&tag=flush")),
    ).toMatchObject({ kind: null, opening: "", tags: ["flush"], sort: "newest" });
  });

  it("asks the API for the kind's category, door opening, and tags", () => {
    const state = readBuildsState(
      new URLSearchParams("kind=door&opening=nxn&tag=flush&sort=fastest"),
    );
    expect(buildsQuery(state)).toMatchObject({
      category: ["door"],
      opening: "nxn",
      tag_slug: ["flush"],
      sort: "fastest_open",
    });
  });

  it("puts the best matches first when searching, unless another order is chosen", () => {
    const sort = (query: string) => readBuildsState(new URLSearchParams(query)).sort;
    expect([sort("q=hipster"), sort("q=hipster&sort=newest"), sort("sort=relevance")]).toEqual([
      "relevance",
      "newest",
      "newest",
    ]);
  });

  it("keeps only the orders the kind has measurements for", () => {
    const sort = (query: string) => buildsQuery(readBuildsState(new URLSearchParams(query))).sort;
    expect([
      sort("kind=flying_machine&sort=fastest_flight"),
      sort("kind=extender&sort=longest"),
      sort("kind=entrance&sort=fastest_closing"),
      sort("kind=utility&sort=fastest"),
      sort("sort=fastest_flight"),
    ]).toEqual(["fastest_flight", "longest_extension", "fastest_close", "newest", "newest"]);
  });

  it("combines the door controls and search in one listing query", () => {
    const state = readBuildsState(
      new URLSearchParams(
        "kind=door&q=piston&edition=bedrock&version=1.21.50&opening=nxn&door_type=trapdoor&pattern=full&pattern_match=exact&creator=42&creator_match=all&restriction_match=exact&width_max=6&closing_time_min=0&has=schematic&has=image&has=sound",
      ),
    );
    expect(buildsQuery(state)).toMatchObject({
      category: ["door"],
      q: "piston",
      edition: "Bedrock",
      version: "1.21.50",
      opening: "nxn",
      door_orientation: ["Trapdoor"],
      pattern_slug: ["full"],
      pattern_match: "exact",
      creator_name_id: [42],
      creator_match: "all",
      restriction_match: "exact",
      width_max: 6,
      closing_time_min: 0,
      has: ["image", "schematic"],
    });
  });
});
