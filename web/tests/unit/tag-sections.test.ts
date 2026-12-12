import { expect, it } from "vitest";
import {
  appliesToText,
  broaderTiers,
  patternSections,
  restrictionSections,
} from "@/features/catalogue/tags";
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
    record_count: 0,
    record_operator: null,
    canonical_unit: null,
    display_unit: null,
    numeric_step: null,
    query_name: null,
    ...fields,
  };
}

it("keeps all tiers in rules order when only one matches", () => {
  const family = { key: "wiring", name: "Wiring", description: "" };
  const tiers: [TagSummary, TagSummary, TagSummary] = [
    tag(1, { family, restriction_type: "wiring-placement", broader: [2, 3] }),
    tag(2, { family, restriction_type: "wiring-placement", broader: [3] }),
    tag(3, { family, restriction_type: "wiring-placement" }),
  ];
  const other = tag(4, {});
  const tags = [other, ...tiers, tag(5, { restriction_type: "component" })];
  expect(restrictionSections(tags, [2, 4])).toEqual([
    { type: "wiring-placement", rows: [{ kind: "family", family, tiers }] },
    { type: "miscellaneous", rows: [{ kind: "single", tag: other }] },
  ]);
  expect(restrictionSections(tags, [5]).map((s) => s.type)).toEqual(["component"]);
  expect(broaderTiers(tiers[0], tiers)).toEqual(tiers.slice(1));
});

it("lists entrance-only patterns separately and drops empty groups after filtering", () => {
  const shared = tag(1, { kind: "pattern", group: "modifier", applies_to: ["Door", "Entrance"] });
  const entrance = tag(2, { kind: "pattern", group: "modifier", applies_to: ["Entrance"] });
  expect(patternSections([entrance, shared], null)).toEqual([
    { group: "modifier", patterns: [shared] },
    { group: "entrance", patterns: [entrance] },
  ]);
  expect(patternSections([entrance, shared], [2])).toEqual([
    { group: "entrance", patterns: [entrance] },
  ]);
  expect(appliesToText(shared)).toContain("Entrance");
  expect(appliesToText({ applies_to: ["Door"] })).toBeNull();
  expect(appliesToText({ applies_to: [] })).toBeNull();
});
