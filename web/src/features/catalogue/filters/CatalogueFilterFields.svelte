<script lang="ts">
  import type { Component, Snippet } from "svelte";
  import type { BuildKind } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import FilterRows from "@/ui/patterns/FilterRows.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import CommonFilters from "./bar/CommonFilters.svelte";
  import DoorFilters from "./bar/DoorFilters.svelte";
  import EntranceFilters from "./bar/EntranceFilters.svelte";
  import ExtenderFilters from "./bar/ExtenderFilters.svelte";
  import FlyingMachineFilters from "./bar/FlyingMachineFilters.svelte";
  import { ListingFilters, type ListingFiltersProps } from "./bar/listing-filters.svelte";
  import PatternFilter from "./bar/PatternFilter.svelte";
  import RestrictionFilter from "./bar/RestrictionFilter.svelte";
  import UtilityFilters from "./bar/UtilityFilters.svelte";

  /**
   * The search and filters of a builds or records listing. Each kind of build lays out its own
   * in named rows; a listing of every kind has only the filters they share, as pills.
   */
  type Props = ListingFiltersProps & {
    searchLabel?: string;
    /** An example search, shown in the empty box in place of the label. */
    searchExample?: string;
    /** Shown between the search and the filters. */
    criterion?: Snippet;
  };
  let { searchLabel, searchExample = searchLabel, criterion, ...props }: Props = $props();
  const bar = new ListingFilters(() => props);

  const layouts: Partial<Record<BuildKind, Component<{ bar: ListingFilters }>>> = {
    door: DoorFilters,
    entrance: EntranceFilters,
    extender: ExtenderFilters,
    flying_machine: FlyingMachineFilters,
    utility: UtilityFilters,
  };
  const Layout = $derived(bar.kind === null ? undefined : layouts[bar.kind]);
</script>

{#if searchLabel}
  <SearchBox
    {...bar.form(["q"])}
    class="basis-full"
    maxlength={1000}
    compact
    label={searchLabel}
    placeholder={searchExample}
    value={props.url.searchParams.get("q") ?? ""}
    submitLabel={m.navSearch()}
    clearLabel={m.navClearSearch()}
  />
{/if}
{#if criterion}<div class="basis-full">{@render criterion()}</div>{/if}
{#if Layout}
  <FilterRows
    toggleLabel={m.recordsFilterToggle({ count: bar.activeCount })}
    open={props.openingError !== undefined}
  >
    <Layout {bar} />
  </FilterRows>
{:else}
  <!-- Few kinds have patterns, but a link from another page can still pick one. -->
  {#if bar.chosen.patterns.length > 0}<PatternFilter {bar} />{/if}
  <RestrictionFilter {bar} />
  <CommonFilters {bar} />
{/if}
