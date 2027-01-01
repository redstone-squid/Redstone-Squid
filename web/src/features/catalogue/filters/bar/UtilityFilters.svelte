<script lang="ts">
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import CommonFilters from "./CommonFilters.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import PatternFilter from "./PatternFilter.svelte";
  import RestrictionRow from "./RestrictionRow.svelte";

  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();
</script>

<RestrictionRow
  {bar}
  types={["wiring-placement", "component", "miscellaneous"]}
  popular={["no-slime-blocks", "no-observers"]}
/>
<FilterRow>
  {#if bar.chosen.patterns.length > 0}<PatternFilter {bar} />{/if}
  <CommonFilters {bar} />
</FilterRow>
