<script lang="ts">
  import OpeningFilter from "@/features/catalogue/filters/OpeningFilter.svelte";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";

  type Props = { bar: ListingFilters; label: string };
  let { bar, label }: Props = $props();
</script>

<FilterRow {label}>
  <OpeningFilter
    {label}
    opening={bar.chosen.opening}
    choices={bar.pending ? undefined : bar.choices.openings}
    error={bar.props.openingError}
    form={bar.form(["opening"])}
    href={(opening) => bar.go({ opening })}
  />
</FilterRow>
