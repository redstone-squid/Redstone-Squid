import type { CollectionItem, TagDetail, TagSummary } from "@/generated/types.gen";
import * as m from "@/locales/messages-workbench.gen";
import { buildFixtures } from "./fixtures";

const tag = (
  id: number,
  slug: string,
  name: string,
  overrides: Partial<TagSummary> = {},
): TagSummary => ({
  id,
  slug,
  key: slug.replaceAll("-", "_"),
  name,
  edition: null,
  query_name: null,
  authority: "official",
  kind: "restriction",
  value_type: "none",
  group: null,
  applies_to: ["door"],
  restriction_type: "wiring-placement",
  record_operator: "present",
  canonical_unit: null,
  display_unit: null,
  numeric_step: null,
  aliases: [],
  description: null,
  build_count: 4,
  broader: [],
  ...overrides,
});

/** A pattern with each kind of picture, and a family's tiers. */
export function tagFixtures() {
  const [copper] = buildFixtures();
  const pattern = (id: number, name: string, overrides: Partial<TagSummary>) =>
    tag(id, `pattern-${String(id)}`, name, {
      kind: "pattern",
      restriction_type: null,
      ...overrides,
    });
  return {
    illustrated: pattern(1, m.storyIrisDoor(), {
      illustration: { closed: "/fixtures/iris-door.svg", open: "/fixtures/copper-door.svg" },
    }),
    byExample: pattern(2, m.storyFlushDoor(), {
      example: {
        build_id: 1,
        name: copper?.catalogue_name.inline ?? "",
        preview: { kind: "image", url: "/fixtures/copper-door.svg" },
      },
    }),
    unpictured: pattern(3, m.storySeamless(), {}),
    tiers: [
      tag(4, "full-seamless", m.storyFullSeamless()),
      tag(5, "semi-seamless", "Semi Seamless"),
      tag(6, "quart-seamless", "Quart Seamless"),
    ],
  };
}

export const tagDetail = (summary: TagSummary): TagDetail => ({
  ...summary,
  broader: [],
  narrower: [],
  opposite_names: [],
  rules_anchor: null,
  revision: 1,
});

/** One entry of each kind a collection can hold, and one whose build is no longer public. */
export function collectionEntries(): CollectionItem[] {
  const [copper, iris] = buildFixtures();
  if (!copper || !iris) throw new Error("The workbench needs two build fixtures.");
  const holder = {
    build_id: iris.id,
    catalogue_name: iris.catalogue_name,
    given_name: iris.given_name,
    creators: iris.creators,
    preview: iris.preview,
  };
  return [
    {
      id: "build",
      note: m.storyAFastFlush55Door(),
      target: { kind: "build", id: copper.id },
      card: copper,
    },
    {
      id: "record",
      note: null,
      target: { kind: "record", id: 902 },
      card: {
        catalogue_name: {
          formal: { first_line: m.storySmallestIris(), second_line: null },
          inline: m.storySmallestIris(),
        },
        edition: "Java",
        slug: "smallest-iris",
        criterion: "smallest",
        deciding_value: { value: 180, unit: "blocks", display: m.buildBlocks({ count: 180 }) },
        holders: [holder],
      },
    },
    {
      id: "creator",
      note: null,
      target: { kind: "creator", id: "00000000-0000-4000-8000-000000000001" },
      card: {
        id: "00000000-0000-4000-8000-000000000001",
        name: "CircuitSage",
        avatar_url: null,
      },
    },
    {
      id: "tag",
      note: null,
      target: { kind: "tag", id: 4 },
      card: {
        name: m.storyFullSeamless(),
        slug: "full-seamless",
        kind: "restriction",
        definition: null,
      },
    },
    { id: "gone", note: null, target: null, card: null },
  ];
}
