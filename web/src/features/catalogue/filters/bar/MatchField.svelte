<script lang="ts">
  import type { SetMatchMode } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";

  /**
   * How a build's tags must compare with those chosen. The `fallback` mode submits nothing, so
   * it stays out of the URL; null submits every mode, for a page whose missing field means
   * something else.
   */
  type Props = { name: string; value: SetMatchMode; fallback?: SetMatchMode | null };
  let { name, value, fallback = "any" }: Props = $props();
  const submitted = (mode: SetMatchMode) => (mode === fallback ? "" : mode);
</script>

<SegmentedControl
  mode="radio"
  label={m.recordsFilterMatch()}
  {name}
  value={submitted(value)}
  items={[
    { value: submitted("any"), label: m.recordsFilterMatchAny() },
    { value: submitted("all"), label: m.recordsFilterMatchAll() },
    { value: submitted("exact"), label: m.recordsFilterMatchExact() },
  ]}
/>
