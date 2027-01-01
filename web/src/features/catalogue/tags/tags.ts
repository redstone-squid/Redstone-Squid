import type { PatternGroup, TagFamily, TagSummary } from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";
import { buildKindLabel } from "@/locales/vocabulary.gen";

/**
 * How the pattern and restriction pages arrange tags: pattern modifiers first, then the door
 * rules' sections, and restriction families shown as one row of tiers.
 */

type PatternSection = {
  group: PatternGroup | "entrance";
  patterns: TagSummary[];
};

type RestrictionRow =
  { kind: "family"; family: TagFamily; tiers: TagSummary[] } | { kind: "single"; tag: TagSummary };

type RestrictionSection = { type: string; rows: RestrictionRow[] };

export const PATTERN_GROUPS = [
  "modifier",
  "door_block_arrangement",
  "door_block_composition",
  "hallway_arrangement",
  "hallway_composition",
] as const satisfies PatternGroup[];

// The door rules' order, which the API's restriction types don't carry.
const RESTRICTION_TYPES = ["wiring-placement", "animated", "component", "miscellaneous"];

/**
 * Patterns by rules group, in the order given, then patterns only entrances use. Empty sections
 * are left out, so a filter hides the sections it empties.
 */
export function patternSections(patterns: TagSummary[]): PatternSection[] {
  const entrance = (tag: TagSummary) => !tag.applies_to.includes("door");
  return [
    ...PATTERN_GROUPS.map((group) => ({
      group,
      patterns: patterns.filter((tag) => tag.group === group && !entrance(tag)),
    })),
    { group: "entrance" as const, patterns: patterns.filter(entrance) },
  ].filter((section) => section.patterns.length > 0);
}

/**
 * Restrictions by type in rules order, each family as one row where its first tier stands. A
 * filter keeps a whole family when any of its tiers matches.
 */
export function restrictionSections(restrictions: TagSummary[]): RestrictionSection[] {
  const families = Map.groupBy(
    restrictions.filter((tag) => tag.family != null),
    (tag) => tag.family?.key,
  );
  const rows = new Map<string, RestrictionRow[]>();
  const placed = new Set<string>();
  for (const tag of restrictions) {
    const type = tag.restriction_type ?? "miscellaneous";
    const section = rows.get(type) ?? [];
    rows.set(type, section);
    if (tag.family == null) {
      section.push({ kind: "single", tag });
      continue;
    }
    if (placed.has(tag.family.key)) continue;
    placed.add(tag.family.key);
    const tiers = families.get(tag.family.key) ?? [];
    section.push({ kind: "family", family: tag.family, tiers });
  }
  // An unknown type (-1) becomes the largest index, so it sorts last.
  const order = (type: string) => RESTRICTION_TYPES.indexOf(type) >>> 0;
  return [...rows]
    .filter(([, section]) => section.length > 0)
    .toSorted(([a], [b]) => order(a) - order(b))
    .map(([type, section]) => ({ type, rows: section }));
}

/** The build kinds a tag covers, or null for doors alone, which is what most tags cover. */
export function appliesToText(tag: Pick<TagSummary, "applies_to">): string | null {
  if (tag.applies_to.length === 0 || (tag.applies_to.length === 1 && tag.applies_to[0] === "door"))
    return null;
  return m.tagsAppliesTo({ kinds: formatList(tag.applies_to.map((kind) => buildKindLabel(kind))) });
}
