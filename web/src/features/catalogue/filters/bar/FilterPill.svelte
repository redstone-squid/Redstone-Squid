<script lang="ts">
  import type { ComponentProps, Snippet } from "svelte";
  import * as m from "@/locales/messages.gen";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";

  /** One filter as a pill whose panel edits `fields`, the query fields that clearing it removes. */
  type Props = Pick<
    ComponentProps<typeof FilterButton>,
    "label" | "value" | "active" | "muted" | "folded" | "shape" | "onopen"
  > & {
    bar: ListingFilters;
    fields: Parameters<ListingFilters["form"]>[0];
    /** The fields' other values, which the panel doesn't show but must keep. */
    kept?: [string, string][];
    /** Where clearing leads, when that is not just without `fields`. */
    clearHref?: string;
    /** The panel's heading, when it says more than the pill. */
    title?: string;
    children: Snippet;
  };
  let {
    bar,
    fields,
    kept = [],
    clearHref,
    label,
    title = label,
    children,
    ...state
  }: Props = $props();
  const destination = $derived(bar.form(fields));
</script>

<FilterButton
  {label}
  {...state}
  clearHref={clearHref ?? bar.go(Object.fromEntries(fields.map((field) => [field, null])))}
  labels={{ clear: m.recordsFilterClear({ filter: label }) }}
>
  <FilterPanel
    action={destination.action}
    hidden={[...destination.hidden, ...kept]}
    {title}
    applyLabel={m.recordsFilterApply()}
    {children}
  />
</FilterButton>
