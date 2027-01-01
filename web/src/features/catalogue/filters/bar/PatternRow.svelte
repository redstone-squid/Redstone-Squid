<script lang="ts">
  import { partition } from "es-toolkit";
  import type { PatternGroup } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import PatternIcon from "@/features/catalogue/tags/PatternIcon.svelte";
  import FilterPictures from "@/ui/patterns/FilterPictures.svelte";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import { unavailable, type ListingFilters } from "./listing-filters.svelte";
  import PatternFilter from "./PatternFilter.svelte";

  /**
   * The patterns most doors have, each a picture that adds or removes it, then a menu of them all.
   * The menu's button names the chosen patterns that have no picture here.
   */
  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();

  // Named here too, since the records page shows the row before its choices load.
  const COMMON: { slug: string; group: PatternGroup; name: () => string }[] = [
    { slug: "regular", group: "door_block_arrangement", name: m.recordsPatternRegular },
    { slug: "funnel", group: "door_block_arrangement", name: m.recordsPatternFunnel },
    { slug: "cave", group: "door_block_arrangement", name: m.recordsPatternCave },
    { slug: "vault", group: "door_block_arrangement", name: m.recordsPatternVault },
    { slug: "glass", group: "door_block_composition", name: m.recordsPatternGlass },
    { slug: "lamp", group: "door_block_composition", name: m.recordsPatternLamp },
    { slug: "full-tnt", group: "hallway_composition", name: m.recordsPatternFullTnt },
    { slug: "circle", group: "hallway_arrangement", name: m.recordsPatternCircle },
    { slug: "carpet", group: "hallway_composition", name: m.recordsPatternCarpet },
  ];
  const { patterns, pattern_match: match } = $derived(bar.chosen);
  const groupOf = $derived(
    new Map<string, PatternGroup | null | undefined>([
      ...bar.choices.patterns.map((option) => [option.value, option.pattern_group] as const),
      ...COMMON.map(({ slug, group }) => [slug, group] as const),
    ]),
  );
  /** Whether builds need only one of the chosen patterns, which takes two to mean anything. */
  const alternatives = $derived(match === "any" && patterns.length > 1);

  const go = (chosen: string[]) =>
    bar.go({
      pattern: chosen,
      pattern_match:
        chosen.length > 0 && match === "exact"
          ? "exact"
          : chosen.length > 1 && !alternatives
            ? "all"
            : null,
    });

  const pictures = $derived(
    COMMON.map(({ slug, group, name }) => {
      const current = patterns.includes(slug);
      const others = patterns.filter((other) => other !== slug);
      // Doors rarely have two patterns of a group, so picking a second one swaps them.
      const kept = alternatives ? others : others.filter((other) => groupOf.get(other) !== group);
      const option = bar.choices.patterns.find(({ value }) => value === slug);
      return {
        value: slug,
        label: bar.names.get(slug) ?? name(),
        current,
        // The choices count what goes with every chosen pattern, so they can't rule out a swap.
        disabled:
          !current &&
          !bar.pending &&
          kept.length === others.length &&
          (option === undefined || unavailable(option)),
        href: go(current ? others : [...kept, slug]),
      };
    }),
  );
  const [pictured, others] = $derived(
    partition(patterns, (slug) => COMMON.some((each) => each.slug === slug)),
  );
  const compared = $derived(
    match === "exact"
      ? m.recordsFilterMatchExact()
      : alternatives
        ? m.recordsFilterMatchAny()
        : undefined,
  );
</script>

<FilterRow label={m.recordsFilterPattern()}>
  <FilterPictures label={m.recordsFilterPattern()} items={pictures}>
    {#snippet picture({ value })}<PatternIcon slug={value} />{/snippet}
    {#snippet more()}
      <PatternFilter
        {bar}
        shape="segment"
        label={m.recordsFilterOtherPatterns()}
        value={others.length > 0
          ? bar.named(others, (count) => m.recordsFilterPatternCount({ count }), { match })
          : compared}
        active={others.length > 0 || (patterns.length > 0 && compared !== undefined)}
        clearHref={bar.go({
          pattern: pictured,
          pattern_match: pictured.length > 1 ? "all" : null,
        })}
      />
    {/snippet}
  </FilterPictures>
</FilterRow>
