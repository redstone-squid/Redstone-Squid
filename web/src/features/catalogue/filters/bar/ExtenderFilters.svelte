<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { extenderDirectionLabel } from "@/locales/vocabulary.gen";
  import { lowercase } from "@/navigation/query";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import { EXTENDER_DIRECTIONS } from "@/features/catalogue/filters/catalogue-filters";
  import LengthRow from "./LengthRow.svelte";
  import CommonFilters from "./CommonFilters.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import PatternFilter from "./PatternFilter.svelte";
  import PickRow from "./PickRow.svelte";
  import RestrictionRow from "./RestrictionRow.svelte";

  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();
</script>

<LengthRow {bar} />
<PickRow
  label={m.recordsFilterDirection()}
  any={bar.chosen.extender_direction === null}
  clearHref={bar.go({ direction: null })}
  items={EXTENDER_DIRECTIONS.map((direction) => ({
    label: extenderDirectionLabel(direction) ?? direction,
    href: bar.go({ direction: lowercase(direction) }),
    current: direction === bar.chosen.extender_direction,
    disabled: !bar.pending && !(bar.choices.extender_directions ?? []).includes(direction),
  }))}
/>
<RestrictionRow
  {bar}
  types={["wiring-placement", "component", "miscellaneous"]}
  popular={["full-seamless", "no-slime-blocks", "no-observers"]}
/>
<FilterRow>
  {#if bar.chosen.patterns.length > 0}<PatternFilter {bar} />{/if}
  <CommonFilters {bar} />
</FilterRow>
