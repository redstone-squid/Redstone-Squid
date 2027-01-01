<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FilterNote from "./FilterNote.svelte";
  import FilterPill from "./FilterPill.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import MatchField from "./MatchField.svelte";

  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();
  const { patterns, patternMatch } = $derived(bar.chosen);
  const empty = $derived(bar.exhausted(bar.choices.patterns));
</script>

<FilterPill
  {bar}
  fields={["pattern", "pattern_match"]}
  label={m.recordsFilterPattern()}
  value={bar.named(patterns, (count) => m.recordsFilterPatternCount({ count }), {
    match: patternMatch,
  })}
  active={patterns.length > 0}
  muted={empty}
>
  <MatchField name="pattern_match" value={patternMatch} />
  <ChoiceGroup
    type="checkbox"
    name="pattern"
    label={m.recordsFilterPattern()}
    labelVisibility="hidden"
    options={bar.options(bar.choices.patterns, patterns, { counted: patternMatch !== "exact" })}
    value={patterns}
    search={{
      label: m.recordsFilterSearch(),
      empty: m.recordsFilterNoChoices(),
      focusOnOpen: true,
    }}
  />
  <FilterNote {empty} pending={bar.pending} failed={bar.props.failed} />
</FilterPill>
