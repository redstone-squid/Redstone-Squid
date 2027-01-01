<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { searchFieldLabel } from "@/locales/vocabulary.gen";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import BoundsFields from "./BoundsFields.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";

  /** How far an extender reaches: the common lengths as links, and a range behind "Other". */
  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();

  // Almost every extender is this long.
  const PICKS = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
  const label = $derived(searchFieldLabel("extender_length") ?? "");
  const range = $derived(bar.range("length"));
  const min = $derived(range?.min ?? null);
  const max = $derived(range?.max ?? null);
  const picked = $derived(min !== null && min === max && PICKS.includes(min));
  const other = $derived(picked ? undefined : bar.rangeText("length"));
  const form = $derived(bar.form(["length_min", "length_max"]));
</script>

<FilterRow {label}>
  <SegmentedControl
    {label}
    items={[
      {
        label: m.recordsFilterAny(),
        href: bar.go({ length_min: null, length_max: null }),
        current: min === null && max === null,
      },
      ...PICKS.map((length) => {
        const current = picked && length === min;
        return {
          label: String(length),
          href: bar.go({ length_min: length, length_max: length }),
          current,
          disabled:
            !bar.pending && !current && !(bar.choices.extender_lengths ?? []).includes(length),
        };
      }),
    ]}
  >
    {#snippet more()}
      <FilterButton
        shape="segment"
        label={m.doorOpeningOther()}
        value={other}
        active={other !== undefined}
      >
        <FilterPanel
          action={form.action}
          hidden={form.hidden}
          title={label}
          applyLabel={m.recordsFilterApply()}
        >
          <BoundsFields {bar} fields={["length"]} />
        </FilterPanel>
      </FilterButton>
    {/snippet}
  </SegmentedControl>
</FilterRow>
