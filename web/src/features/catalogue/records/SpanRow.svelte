<script lang="ts">
  import type { Snippet } from "svelte";
  import type { SpanSearchEntry } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import { buildName } from "@/features/catalogue/builds/presentation";
  import { doorOpeningName } from "@/features/catalogue/filters/door-opening";
  import { describeSpanRegion } from "./door-regions";
  import { HOLDER_LIMIT, spanDestination } from "./presentation";

  /**
   * A record over many sizes as one row of a `List`, as in search results: each range of sizes,
   * the door that wins it and its volume. A search for one size shows only the winner there.
   */
  type Props = {
    record: SpanSearchEntry;
    compact?: boolean;
    highlight?: Snippet<[string, string, number?]>;
    children?: Snippet;
  };
  let { record, compact = false, highlight, children }: Props = $props();
  const at = $derived(record.opening && doorOpeningName(...record.opening));
  const ranges = $derived(compact ? record.ranges.slice(0, 1) : record.ranges);
  const remaining = $derived(record.remaining_ranges + record.ranges.length - ranges.length);
</script>

<ListItem href={spanDestination(record).href()}>
  {#snippet title()}
    {#if highlight}{@render highlight(record.catalogue_name.inline, "title")}{:else}{record
        .catalogue_name.inline}{/if}
  {/snippet}
  {#each ranges as { region, holders, volumes }, index (index)}
    {@const sizes = at ?? describeSpanRegion(region, record.span.shape).opening}
    {@const names = formatList(holders.slice(0, HOLDER_LIMIT).map(buildName))}
    <Text size="sm" tone="muted">
      {m.recordsSpanRange({ sizes, door: names === "" ? m.recordsRegionNoHolder() : names })}
      {#each volumes as volume (volume)}
        · {m.recordsSpanVolume({ volume })}{/each}
    </Text>
  {/each}
  {#if at !== null && ranges.length === 0}
    <Text size="sm" tone="muted">{m.recordsSpanNoDoor({ size: at })}</Text>
  {/if}
  {#if remaining > 0}
    <Text size="sm" tone="muted">{m.recordsSpanMore({ count: remaining })}</Text>
  {/if}
  {@render children?.()}
</ListItem>
