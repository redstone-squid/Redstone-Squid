import { partition } from "es-toolkit";

export type Scaling = "expandable" | "tileable";

/** The official restriction tags that say a door scales, by family. */
export const SCALING: Record<Scaling, { tiers: readonly string[] }> = {
  expandable: { tiers: ["infinitely_expandable", "finitely_expandable"] },
  tileable: { tiers: ["full_tileable", "semi_tileable"] },
};

const familyOf = (tag: string): Scaling | undefined =>
  (["expandable", "tileable"] as const).find(
    (family) => tag === family || SCALING[family].tiers.includes(tag),
  );

/** The family a door's tags put it in, or null when they name neither or both. */
export function scalingOf(tags: readonly string[]): Scaling | null {
  const families = new Set(tags.flatMap((tag) => familyOf(tag) ?? []));
  return families.size === 1 ? ([...families][0] ?? null) : null;
}

/**
 * A door's restriction tags, divided between the scaling control and the restriction picker,
 * which both save to the one `restrictions` answer. A build tagged with both families keeps
 * its tags in the picker, since the control shows only one, and so does a form without it.
 */
export class RestrictionTags {
  /** The tags the scaling control sets. */
  readonly scaling: string[];
  /** The tags the picker shows. */
  readonly picked: string[];
  readonly #divided: boolean;

  constructor(
    readonly all: string[],
    hasControl: boolean,
  ) {
    const both = scalingOf(all) === null && all.some((tag) => familyOf(tag) !== undefined);
    this.#divided = hasControl && !both;
    [this.picked, this.scaling] = partition(all, (tag) => this.offers(tag));
  }

  /** Whether the picker offers `tag` rather than leaving it to the scaling control. */
  offers(tag: string): boolean {
    return !this.#divided || familyOf(tag) === undefined;
  }

  withPicked(tags: string[]): string[] {
    return [...this.scaling, ...tags];
  }

  withScaling(tags: string[]): string[] {
    return [...this.picked, ...tags];
  }
}
