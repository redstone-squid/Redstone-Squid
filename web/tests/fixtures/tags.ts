import type { TagDetail, TagSummary } from "@/generated/types.gen";

type Problem = (request: Request, status: number, code: string) => Response;

const base = {
  edition: null,
  query_name: null,
  authority: "official",
  value_type: "none",
  group: null,
  applies_to: ["Door"],
  restriction_type: null,
  record_operator: "present",
  canonical_unit: null,
  display_unit: null,
  numeric_step: null,
  aliases: [],
  description: null,
  build_count: 0,
  illustration: null,
  example: null,
  family: null,
  broader: [],
} satisfies Partial<TagSummary>;

const seamless = {
  key: "seamless",
  name: "Seamless",
  description: "A seamless door hides its circuitry from the hallway.",
};

/** A pattern, a two-tier family, a restriction of its own and a community tag. */
const fixtureTags: TagSummary[] = [
  {
    ...base,
    id: 1,
    slug: "regular",
    key: "regular",
    name: "Regular",
    kind: "pattern",
    group: "door_block_arrangement",
    description: "The closed door fills a flat rectangle.",
    build_count: 12,
  },
  {
    ...base,
    id: 2,
    slug: "full-seamless",
    key: "full_seamless",
    name: "Full Seamless",
    kind: "restriction",
    restriction_type: "wiring-placement",
    description: "Circuitry is hidden when the door is open and closed.",
    family: seamless,
    broader: [3],
    build_count: 4,
  },
  {
    ...base,
    id: 3,
    slug: "semi-seamless",
    key: "semi_seamless",
    name: "Semi Seamless",
    kind: "restriction",
    restriction_type: "wiring-placement",
    aliases: ["semi seam"],
    description: "Circuitry is hidden in the open hallway.",
    family: seamless,
    build_count: 9,
  },
  {
    ...base,
    id: 4,
    slug: "zero-tick",
    key: "zero_tick",
    name: "Zero tick",
    kind: "restriction",
    restriction_type: "miscellaneous",
    applies_to: ["Door", "Entrance"],
    build_count: 1,
  },
  {
    ...base,
    id: 5,
    slug: "compact",
    key: "compact",
    name: "Compact",
    authority: "user",
    kind: "showcase",
    record_operator: null,
    build_count: 2,
  },
];

const related = (ids: number[]) =>
  fixtureTags
    .filter((tag) => ids.includes(tag.id))
    .map(({ id, slug, name }) => ({ id, slug, name }));

function detail(tag: TagSummary): TagDetail {
  return {
    ...tag,
    tiers: fixtureTags.filter((t) => tag.family && t.family?.key === tag.family.key),
    implied_tier_ids: tag.broader,
    broader: related(tag.broader),
    narrower: related(
      fixtureTags.filter((other) => other.broader.includes(tag.id)).map((other) => other.id),
    ),
    opposite_names: [],
    rules_anchor: null,
    revision: 1,
    viewer: null,
  };
}

/** Answer a tag listing or lookup, or return undefined for other paths. */
export function routeTags(request: Request, url: URL, problem: Problem): Response | undefined {
  if (url.pathname === "/v1/tags") {
    const query = url.searchParams;
    const prefix = (query.get("q") ?? "").toLowerCase();
    const matches = fixtureTags.filter(
      (tag) =>
        (query.get("kind") ?? tag.kind) === tag.kind &&
        (query.get("authority") ?? tag.authority) === tag.authority &&
        [tag.name, ...tag.aliases].some((name) => name.toLowerCase().startsWith(prefix)),
    );
    const items =
      query.get("include_families") === "true"
        ? fixtureTags.filter((t) =>
            matches.some((m) => t === m || (m.family && m.family.key === t.family?.key)),
          )
        : matches;
    return Response.json({ items, total: items.length, next: null, prev: null });
  }
  if (url.pathname === "/v1/tags/lookup") {
    // "old-name" is a former slug of Zero tick.
    const slug =
      url.searchParams.get("slug") === "old-name" ? "zero-tick" : url.searchParams.get("slug");
    const tag = fixtureTags.find((candidate) => candidate.slug === slug);
    return tag === undefined ? problem(request, 404, "not_found") : Response.json(detail(tag));
  }
  return undefined;
}
