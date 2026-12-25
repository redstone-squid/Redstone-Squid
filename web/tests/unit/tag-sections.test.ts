import { render, screen } from "@testing-library/svelte";
import { expect, it } from "vitest";
import CommunityTags from "@/features/catalogue/tags/CommunityTags.svelte";
import TagPage from "@/features/catalogue/tags/TagPage.svelte";
import * as m from "@/locales/messages.gen";
import {
  appliesToText,
  patternSections,
  restrictionSections,
} from "@/features/catalogue/tags/tags";
import type { TagSummary } from "@/generated/types.gen";

function tag(id: number, fields: Partial<TagSummary>): TagSummary {
  return {
    id,
    key: String(id),
    slug: String(id),
    name: String(id),
    authority: "official",
    edition: null,
    kind: "restriction",
    value_type: "none",
    group: null,
    applies_to: ["Door"],
    restriction_type: null,
    aliases: [],
    description: null,
    broader: [],
    build_count: 0,
    record_operator: null,
    canonical_unit: null,
    display_unit: null,
    numeric_step: null,
    query_name: null,
    ...fields,
  };
}

it("keeps all tiers in rules order in a single family", () => {
  const family = { key: "wiring", name: "Wiring", description: "" };
  const tiers: [TagSummary, TagSummary, TagSummary] = [
    tag(1, { family, restriction_type: "wiring-placement", broader: [2, 3] }),
    tag(2, { family, restriction_type: "wiring-placement", broader: [3] }),
    tag(3, { family, restriction_type: "wiring-placement" }),
  ];
  const other = tag(4, {});
  const tags = [other, ...tiers];
  expect(restrictionSections(tags)).toEqual([
    { type: "wiring-placement", rows: [{ kind: "family", family, tiers }] },
    { type: "miscellaneous", rows: [{ kind: "single", tag: other }] },
  ]);
});

it("lists entrance-only patterns separately and drops empty groups after filtering", () => {
  const shared = tag(1, { kind: "pattern", group: "modifier", applies_to: ["Door", "Entrance"] });
  const entrance = tag(2, { kind: "pattern", group: "modifier", applies_to: ["Entrance"] });
  expect(patternSections([entrance, shared])).toEqual([
    { group: "modifier", patterns: [shared] },
    { group: "entrance", patterns: [entrance] },
  ]);
  expect(patternSections([entrance])).toEqual([{ group: "entrance", patterns: [entrance] }]);
  expect(appliesToText(shared)).toContain("Entrance");
  expect(appliesToText({ applies_to: ["Door"] })).toBeNull();
  expect(appliesToText({ applies_to: [] })).toBeNull();
});

it("sends descriptive tags and measurements to builds and keeps rules in their own sections", async () => {
  const { rerender } = render(CommunityTags, {
    community: [
      tag(1, { kind: "showcase", name: "Compact", description: "One chunk", build_count: 7 }),
      tag(2, { kind: "showcase", name: "Pistons", value_type: "numeric" }),
    ],
    official: [tag(3, { kind: "pattern", name: "Iris" }), tag(4, { name: "Observerless" })],
    q: "i",
  });
  expect(screen.getByRole("heading", { name: m.tagsMeasurements() })).toBeVisible();
  expect(screen.getByText(m.tagsBuildCount({ count: 7 }))).toBeVisible();
  for (const [name, path] of [
    ["Compact", "/builds"],
    ["Pistons", "/builds"],
    ["Iris", "/patterns/"],
    ["Observerless", "/restrictions/"],
  ] as const) {
    expect(screen.getByRole("link", { name })).toHaveAttribute(
      "href",
      expect.stringContaining(path),
    );
  }
  await rerender({ community: [], official: [], q: "missing" });
  expect(screen.getByRole("link", { name: m.tagsShowAll() })).toHaveAttribute("href", "/tags");
  await rerender({ q: "" });
  expect(screen.getByText(m.tagsCommunityEmpty())).toBeVisible();
});

it("explains which other record tiers an official restriction qualifies for", () => {
  const family = { key: "wiring", name: "Wiring", description: "Allowed wiring" };
  const strict = tag(1, { family, name: "No wiring", slug: "no-wiring", broader: [2] });
  const weaker = tag(2, { family, name: "Hidden wiring", slug: "hidden-wiring" });
  render(TagPage, {
    tag: {
      ...strict,
      revision: 1,
      broader: [],
      narrower: [],
      opposite_names: [],
      rules_anchor: null,
      implied_tier_ids: [2],
    },
    family: [strict, weaker],
    builds: [],
    records: [],
    signInHref: "/login",
  });
  expect(
    screen.getByText(m.tagsAlsoCounts({ name: strict.name, tiers: weaker.name })),
  ).toBeVisible();
  expect(screen.getByRole("link", { name: weaker.name })).toHaveAttribute(
    "href",
    "/restrictions/hidden-wiring",
  );
});
