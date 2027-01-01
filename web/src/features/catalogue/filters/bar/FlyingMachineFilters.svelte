<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { flightLabel } from "@/locales/vocabulary.gen";
  import { lowercase } from "@/navigation/query";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import BoundsFields from "./BoundsFields.svelte";
  import {
    boundsFor,
    FLIGHTS,
    FLYING_MACHINE,
  } from "@/features/catalogue/filters/catalogue-filters";
  import FilterPill from "./FilterPill.svelte";
  import CommonFilters from "./CommonFilters.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import PickRow from "./PickRow.svelte";
  import RestrictionRow from "./RestrictionRow.svelte";

  /** Only movements within the speed, push limit and pinhole bounds count towards the directions. */
  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();
  const labels = {
    speed: m.buildSpeed,
    push_limit: m.buildPushLimit,
    pinhole_size: m.buildPinholeSize,
    piston_count: m.buildPistons,
  };
</script>

<PickRow
  label={m.recordsFilterDirection()}
  any={bar.chosen.flight === null}
  clearHref={bar.go({ flight: null })}
  items={FLIGHTS.map((flight) => ({
    label: flightLabel(flight),
    href: bar.go({ flight: lowercase(flight) }),
    current: flight === bar.chosen.flight,
    disabled: !bar.pending && !(bar.choices.flights ?? []).includes(flight),
  }))}
/>
<FilterRow label={m.recordsFilterMeasurements()}>
  {#each FLYING_MACHINE as field (field)}
    <FilterPill
      {bar}
      fields={boundsFor([field])}
      shape="box"
      label={labels[field]()}
      value={bar.rangeText(field) ?? m.recordsFilterAny()}
      active={bar.bounded([field])}
    >
      <BoundsFields {bar} fields={[field]} />
    </FilterPill>
  {/each}
</FilterRow>
<RestrictionRow
  {bar}
  types={["component", "miscellaneous"]}
  popular={["slimeless", "push-only", ...(bar.builds ? ["no-redstone-blocks"] : [])]}
/>
<FilterRow><CommonFilters {bar} /></FilterRow>
