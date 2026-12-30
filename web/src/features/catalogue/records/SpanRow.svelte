<script lang="ts">
  import type { Snippet } from "svelte";
  import type { MultiSizeSearchEntry } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import { buildName } from "@/features/catalogue/builds/presentation";
  import { doorOpeningName } from "@/features/catalogue/filters/door-opening";
  import { describeRegion } from "./door-regions";
  import { HOLDER_LIMIT, multiSizeDestination, volumeText } from "./presentation";

  /**
   * A record over many sizes as one row of a `List`, as in search results: the searched size, or
   * the first range of sizes, with the door that wins it and its volume.
   */
  type Props = {
    record: MultiSizeSearchEntry;
    highlight?: Snippet<[string, string, number?]>;
    children?: Snippet;
  };
  let { record, highlight, children }: Props = $props();
  const at = $derived(record.opening && doorOpeningName(...record.opening));
  const best = $derived(record.ranges[0]);
  const remaining = $derived(record.remaining_ranges + record.ranges.length - 1);
</script>

<ListItem href={multiSizeDestination(record).href()}>
  {#snippet title()}
    {#if highlight}{@render highlight(record.catalogue_name.inline, "title")}{:else}{record
        .catalogue_name.inline}{/if}
  {/snippet}
  {#if best !== undefined}
    {@const sizes = at ?? describeRegion(best.region, record.span.shape).opening}
    {@const names = formatList(best.holders.slice(0, HOLDER_LIMIT).map(buildName))}
    <Text size="sm" tone="muted">
      {m.recordsSpanRange({
        sizes,
        door: names === "" ? m.recordsRegionNoHolder() : names,
      })}{#if best.volume}&nbsp;· {volumeText(best.volume)}{/if}{#if remaining > 0}&nbsp;· {m.recordsSpanMore(
          { count: remaining },
        )}{/if}
    </Text>
  {:else if at !== null}
    <Text size="sm" tone="muted">{m.recordsSpanNoDoor({ size: at })}</Text>
  {/if}
  {@render children?.()}
</ListItem>
