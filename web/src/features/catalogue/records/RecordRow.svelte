<script lang="ts">
  import type { Snippet } from "svelte";
  import type {
    CatalogueName,
    RecordCriterion,
    RecordHolderSummary,
    RecordMetric,
    RecordRelease,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import { buildName, holderBuild } from "@/features/catalogue/builds/presentation";
  import { HOLDER_LIMIT, recordHref } from "./presentation";
  import { recordMeasurements } from "@/features/catalogue/measurements";
  import type { Edition } from "./records-route";

  /**
   * A record summary as one row of a `List`, as in search results: its holders' thumbnail and
   * names, and the headline number when there are metrics.
   */
  type Props = {
    highlight?: Snippet<[string, string, number?]>;
    children?: Snippet;
    record: {
      record_id: number;
      catalogue_name: CatalogueName;
      edition: Edition;
      criterion?: RecordCriterion;
      metrics?: Record<string, RecordMetric>;
      holders?: RecordHolderSummary[];
      /** The release the row links to, or all-time when null or omitted. */
      release?: RecordRelease | null;
    };
  };
  let { record, highlight, children }: Props = $props();
  const holders = $derived(record.holders ?? []);
  const measurements = $derived(
    record.criterion === undefined
      ? []
      : recordMeasurements({ criterion: record.criterion, metrics: record.metrics }).slice(0, 1),
  );
</script>

{#snippet thumbnail()}
  {#if holders[0]}
    <BuildPreview build={holderBuild(holders[0])} thumbnail="square" class="size-10 rounded-xs" />
  {/if}
{/snippet}
{#snippet headline()}
  <StatGroup layout="inline" size="sm" items={measurements} />
{/snippet}

<ListItem
  href={recordHref(record)}
  leading={holders.length > 0 ? thumbnail : undefined}
  trailing={measurements.length > 0 ? headline : undefined}
>
  {#snippet title()}
    {#if highlight}{@render highlight(record.catalogue_name.inline, "title")}{:else}{record
        .catalogue_name.inline}{/if}
  {/snippet}
  {#each holders.slice(0, HOLDER_LIMIT) as holder (holder.build_id)}
    <Text size="sm" tone="muted">
      {#if highlight}{@render highlight(
          buildName(holder),
          "holder_title",
          holder.build_id,
        )}{:else}{buildName(holder)}{/if}
    </Text>
  {/each}
  {#if holders.length > HOLDER_LIMIT}
    <Text size="sm" tone="muted"
      >{m.recordMoreHolders({ count: holders.length - HOLDER_LIMIT })}</Text
    >
  {/if}
  {@render children?.()}
</ListItem>
