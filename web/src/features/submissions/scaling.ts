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
 * Whether the scaling control asks about `tag`, so the restriction picker need not. A build
 * tagged with both families keeps its tags in the picker, since the control shows only one.
 */
export function asksAbout(tag: string, tags: readonly string[]): boolean {
  const both = scalingOf(tags) === null && tags.some((item) => familyOf(item) !== undefined);
  return !both && familyOf(tag) !== undefined;
}
