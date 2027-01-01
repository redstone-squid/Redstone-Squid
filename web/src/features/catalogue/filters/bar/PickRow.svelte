<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";

  /** A row with every value of a filter that takes one, each a link, after one for any value. */
  type Props = {
    label: string;
    /** Whether none of the values is chosen. */
    any: boolean;
    clearHref: string;
    items: { label: string; href: string; current: boolean; disabled: boolean }[];
  };
  let { label, any, clearHref, items }: Props = $props();
</script>

<FilterRow {label}>
  <SegmentedControl
    {label}
    items={[
      { label: m.recordsFilterAny(), href: clearHref, current: any },
      ...items.map((item) => ({ ...item, disabled: item.disabled && !item.current })),
    ]}
  />
</FilterRow>
