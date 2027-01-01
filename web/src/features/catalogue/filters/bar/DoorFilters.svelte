<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { doorOrientationLabel } from "@/locales/vocabulary.gen";
  import { lowercase } from "@/navigation/query";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import { DOOR_TYPES } from "@/features/catalogue/filters/catalogue-filters";
  import type { ListingFilters } from "./listing-filters.svelte";
  import MoreFilters from "./MoreFilters.svelte";
  import OpeningFilter from "@/features/catalogue/filters/OpeningFilter.svelte";
  import PatternFilter from "./PatternFilter.svelte";
  import PickRow from "./PickRow.svelte";
  import RestrictionRow from "./RestrictionRow.svelte";

  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();
</script>

<FilterRow label={m.doorOpeningLabel()}>
  <OpeningFilter
    opening={bar.chosen.opening}
    choices={bar.pending ? undefined : bar.choices.openings}
    error={bar.props.openingError}
    form={bar.form(["opening"])}
    href={(opening) => bar.go({ opening })}
  />
</FilterRow>
<PickRow
  label={m.recordsFilterDoorType()}
  any={bar.chosen.doorType === null}
  clearHref={bar.go({ door_type: null })}
  items={DOOR_TYPES.map((type) => ({
    label: doorOrientationLabel(type) ?? type,
    href: bar.go({ door_type: lowercase(type) }),
    current: type === bar.chosen.doorType,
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
