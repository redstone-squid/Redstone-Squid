<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import CommonFilters from "./CommonFilters.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import OpeningRow from "./OpeningRow.svelte";
  import PatternFilter from "./PatternFilter.svelte";
  import RestrictionRow from "./RestrictionRow.svelte";

  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();
</script>

<OpeningRow {bar} label={m.entranceOpeningLabel()} />
<RestrictionRow
  {bar}
  types={["wiring-placement", "component", "miscellaneous"]}
  popular={["full-seamless", "no-slime-blocks", "no-observers", "full-floor-hipster"]}
/>
<FilterRow>
  <PatternFilter {bar} />
  <CommonFilters {bar} />
</FilterRow>
