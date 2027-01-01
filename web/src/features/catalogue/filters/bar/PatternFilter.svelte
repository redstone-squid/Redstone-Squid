<script lang="ts">
  import { sortBy } from "es-toolkit";
  import type { ComponentProps } from "svelte";
  import * as m from "@/locales/messages.gen";
  import PatternIcon from "@/features/catalogue/tags/PatternIcon.svelte";
  import { PATTERN_GROUPS } from "@/features/catalogue/tags/tags";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FilterNote from "./FilterNote.svelte";
  import FilterPill from "./FilterPill.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import MatchField from "./MatchField.svelte";

  /** Every pattern in one pill. The other props replace how the pill sums up the chosen ones. */
  type Props = { bar: ListingFilters } & Partial<
    Pick<ComponentProps<typeof FilterPill>, "label" | "value" | "active" | "clearHref" | "shape">
  >;
  let { bar, ...pill }: Props = $props();
  const { patterns, pattern_match: match } = $derived(bar.chosen);
  const empty = $derived(bar.exhausted(bar.choices.patterns));
  const sorted = $derived(
    sortBy(bar.choices.patterns, [
      ({ pattern_group: group }) =>
        group == null ? PATTERN_GROUPS.length : PATTERN_GROUPS.indexOf(group),
    ]),
  );
</script>

<FilterPill
  {bar}
  fields={["pattern", "pattern_match"]}
  label={m.recordsFilterPattern()}
  title={m.recordsFilterPattern()}
  value={bar.named(patterns, (count) => m.recordsFilterPatternCount({ count }), { match })}
  active={patterns.length > 0}
  muted={empty}
  {...pill}
>
  <MatchField name="pattern_match" value={match} />
  <ChoiceGroup
    type="checkbox"
    name="pattern"
    label={m.recordsFilterPattern()}
    labelVisibility="hidden"
    options={bar.options(sorted, patterns, { counted: match !== "exact" })}
    value={patterns}
    search={{
      label: m.recordsFilterSearch(),
      empty: m.recordsFilterNoChoices(),
      focusOnOpen: true,
    }}
  >
    {#snippet picture({ value })}<PatternIcon slug={value} />{/snippet}
  </ChoiceGroup>
  <FilterNote {empty} pending={bar.pending} failed={bar.props.failed} />
</FilterPill>
