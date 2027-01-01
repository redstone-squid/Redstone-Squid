<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { doorOrientationLabel } from "@/locales/vocabulary.gen";
  import { lowercase } from "@/navigation/query";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import { DOOR_TYPES } from "@/features/catalogue/filters/catalogue-filters";
  import type { ListingFilters } from "./listing-filters.svelte";
  import MoreFilters from "./MoreFilters.svelte";
  import OpeningRow from "./OpeningRow.svelte";
  import PatternFilter from "./PatternFilter.svelte";
  import PickRow from "./PickRow.svelte";
  import RestrictionRow from "./RestrictionRow.svelte";

  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();
</script>

<OpeningRow {bar} label={m.doorOpeningLabel()} />
<PickRow
  label={m.recordsFilterDoorType()}
  any={bar.chosen.door_orientation === null}
  clearHref={bar.go({ door_type: null })}
  items={DOOR_TYPES.map((type) => ({
    label: doorOrientationLabel(type) ?? type,
    href: bar.go({ door_type: lowercase(type) }),
    current: type === bar.chosen.door_orientation,
    disabled: !bar.pending && !(bar.choices.door_orientations ?? []).includes(type),
  }))}
/>
<RestrictionRow
  {bar}
  types={["wiring-placement", "component", "animated", "miscellaneous"]}
  popular={[
    "full-seamless",
    "no-slime-blocks",
    "no-observers",
    "dentless",
    "full-floor-hipster",
    "expandable",
  ]}
/>
<FilterRow>
  <PatternFilter {bar} />
  <MoreFilters {bar} />
</FilterRow>
