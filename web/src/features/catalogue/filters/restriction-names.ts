import type {
  BuildKind,
  CatalogueName,
  FormalHeading,
  RecordFilterOption,
} from "@/generated/types.gen";
import { formatAlternatives } from "@/locales/format";
import * as m from "@/locales/messages.gen";
import type { CatalogueFilters } from "./catalogue-filters";

/** What the records page lists of most kinds until the visitor picks restrictions: exactly these. */
export const DEFAULT_RESTRICTIONS: readonly string[] = ["not-locational", "not-directional"];
/** What the records page lists of `kind` until restrictions are picked. Flying machines have too few categories to hide any. */
export const assumedRestrictions = (kind: BuildKind | null): readonly string[] =>
  kind === "flying_machine" ? [] : DEFAULT_RESTRICTIONS;
const DEFAULT_TERMS = [m.recordsTermNotLocational, m.recordsTermNotDirectional];

/** Restriction types, broadest first. */
export const RESTRICTION_TYPES = [
  "wiring-placement",
  "component",
  "animated",
  "miscellaneous",
] as const satisfies readonly NonNullable<RecordFilterOption["restriction_type"]>[];

/**
 * The restrictions people look for most, in the order a name lists them. `term` is how the
 * catalogue writes the restriction after a name; the records page puts `name` in front instead.
 */
const POPULAR: {
  slug: string;
  kind: "component" | "wiring-placement";
  name: () => string;
  term?: () => string;
}[] = [
  {
    slug: "no-slime-blocks",
    kind: "component",
    name: m.recordsSlimeless,
    term: m.recordsTermNoSlimeBlocks,
  },
  {
    slug: "no-observers",
    kind: "component",
    name: m.recordsObserverless,
    term: m.recordsTermNoObservers,
  },
  {
    slug: "expandable",
    kind: "wiring-placement",
    name: m.recordsExpandable,
    term: m.recordsExpandable,
  },
  { slug: "full-seamless", kind: "wiring-placement", name: m.recordsFullSeamless },
  { slug: "dentless", kind: "wiring-placement", name: m.recordsDentless },
  { slug: "full-floor-hipster", kind: "wiring-placement", name: m.recordsHipster },
  { slug: "slimeless", kind: "component", name: m.recordsNoSlimeOrHoney },
  { slug: "push-only", kind: "component", name: m.recordsPushOnly },
  { slug: "no-redstone-blocks", kind: "component", name: m.recordsNoRedstoneBlocks },
  { slug: "no-entities", kind: "component", name: m.recordsNoEntities },
];

/** The records page's own names for popular restrictions, by slug in naming order. */
export const popularRestrictions = (): Map<string, string> =>
  new Map(POPULAR.map(({ slug, name }) => [slug, name()]));

/** The popular restrictions' kinds, for a page whose choices have not loaded. */
export const popularRestrictionKinds = POPULAR.map(({ slug, kind }) => [slug, kind] as const);

type Restricted = Pick<CatalogueFilters, "restrictions" | "restriction_match">;

/**
 * What a records listing covers, such as "Observerless Full Seamless Trapdoors". `names` maps
 * the slugs of less common restrictions; the defaults go unsaid.
 */
export function listingName(
  filters: Pick<CatalogueFilters, "kind" | "door_orientation"> & Restricted & { opening?: string },
  names: ReadonlyMap<string, string> = new Map(),
): string {
  const popular = popularRestrictions();
  const picked = filters.restrictions.filter((slug) => !DEFAULT_RESTRICTIONS.includes(slug));
  const words = [
    ...picked.filter((slug) => !popular.has(slug)).map((slug) => names.get(slug) ?? slug),
    ...[...popular].filter(([slug]) => picked.includes(slug)).map(([, name]) => name),
  ];
  const size = /^(\d+)\s*x\s*(\d+)$/i.exec(filters.opening ?? "");
  const nouns = {
    other: m.recordsNounBuilds,
    door:
      filters.door_orientation === "Trapdoor"
        ? m.recordsNounTrapdoors
        : filters.door_orientation === "Skydoor"
          ? m.recordsNounSkydoors
          : m.recordsNounDoors,
    entrance: m.recordsNounEntrances,
    extender: m.recordsNounExtenders,
    flying_machine: m.recordsNounFlyingMachines,
    utility: m.recordsNounUtility,
  };
  return [
    ...(filters.restriction_match === "any" && words.length > 1
      ? [formatAlternatives(words)]
      : words),
    ...(size === null
      ? []
      : [m.doorOpeningExact({ width: Number(size[1]), height: Number(size[2]) })]),
  ].reduceRight(
    (rest, first) => m.recordsNameJoined({ first, rest }),
    nouns[filters.kind ?? "other"](),
  );
}

/**
 * A catalogue name as the records page writes it: "No Observers" after the name becomes
 * "Observerless" in front, and restrictions the listing already assumes are left out.
 */
export function pageName(
  { formal }: CatalogueName,
  { restrictions, restriction_match }: Restricted,
): FormalHeading {
  // Chinese names separate restrictions with an ideographic comma.
  const terms = formal.second_line?.split(/, |、/) ?? [];
  const assumed =
    restriction_match === "exact" &&
    DEFAULT_RESTRICTIONS.every((slug) => restrictions.includes(slug))
      ? DEFAULT_TERMS.map((term) => term())
      : [];
  const front = new Map(POPULAR.flatMap(({ name, term }) => (term ? [[term(), name()]] : [])));
  const rest = terms.filter((term) => !assumed.includes(term) && !front.has(term));
  return {
    first_line: [...front]
      .filter(([term]) => terms.includes(term))
      .reduceRight((rest, [, first]) => m.recordsNameJoined({ first, rest }), formal.first_line),
    second_line:
      rest.length > 0 ? rest.join(formal.second_line?.includes("、") ? "、" : ", ") : null,
  };
}
