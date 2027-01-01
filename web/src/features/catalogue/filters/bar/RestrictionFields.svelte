<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import type { ChoiceOption } from "@/ui/forms/field";
  import FilterNote from "./FilterNote.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import MatchField from "./MatchField.svelte";

  /** A panel's restrictions and how they match. */
  type Props = {
    bar: ListingFilters;
    label: string;
    options: ChoiceOption[];
    value: string[];
    /** Whether the other filters leave none of them. */
    empty: boolean;
  };
  let { bar, label, options, value, empty }: Props = $props();
</script>

<!-- Where the page assumes restrictions, no restriction fields at all mean those, so send the mode. -->
<MatchField
  name="restriction_match"
  value={bar.chosen.restriction_match}
  fallback={bar.assumed.length === 0 ? "all" : null}
/>
{#if options.length > 0}
  <ChoiceGroup
    type="checkbox"
    name="restriction"
    {label}
    labelVisibility="hidden"
    hint={bar.chosen.restriction_match === "exact"
      ? m.recordsFilterRestrictionsExactHint()
      : m.recordsFilterRestrictionsTiersHint()}
    {options}
    {value}
    search={{
      label: m.recordsFilterSearchRestrictions(),
      empty: m.recordsFilterNoChoices(),
      focusOnOpen: true,
    }}
  />
{/if}
<FilterNote {empty} pending={bar.pending} failed={bar.props.failed} />
