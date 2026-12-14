<script lang="ts">
  import type {
    CatalogueName,
    RecordCriterion,
    RecordHolderSummary,
    RecordMetric,
  } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import ListItem from "@/ui/data/ListItem.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import { buildName, holderBuild, recordHref, recordMeasurements } from "./presentation";
  import type { Edition } from "./records-route";

  /**
   * A record summary as one row of a `List`, as in search results: its holders' thumbnail and
   * names, and the headline number when there are metrics.
   */
  type Props = {
    record: {
      record_id: number;
      catalogue_name: CatalogueName;
      edition: Edition;
      criterion?: RecordCriterion;
      metrics?: Record<string, RecordMetric>;
      holders?: RecordHolderSummary[];
      /** The release the row links to, or all-time when null or omitted. */
      release?: { version_id: number } | null;
    };
  };
  let { record }: Props = $props();
  const holders = $derived(record.holders ?? []);
  const measurements = $derived(
    record.criterion === undefined
      ? []
      : recordMeasurements({ criterion: record.criterion, metrics: record.metrics }).slice(0, 1),
  );
  const description = $derived(
    holders.length > 0 ? formatList(holders.map((holder) => buildName(holder))) : undefined,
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
  title={record.catalogue_name.inline}
  href={recordHref(record)}
  {description}
  leading={holders.length > 0 ? thumbnail : undefined}
  trailing={measurements.length > 0 ? headline : undefined}
/>
