<script lang="ts">
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import MoreFilters from "./MoreFilters.svelte";
  import PatternFilter from "./PatternFilter.svelte";
  import RestrictionRow from "./RestrictionRow.svelte";

  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();
</script>

<RestrictionRow
  {bar}
  types={["wiring-placement", "component", "miscellaneous"]}
  popular={["full-seamless", "no-slime-blocks", "no-observers", "full-floor-hipster"]}
/>
<FilterRow>
  <PatternFilter {bar} />
  <MoreFilters {bar} />
</FilterRow>
