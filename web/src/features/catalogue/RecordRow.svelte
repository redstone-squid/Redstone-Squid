<script lang="ts">
  import type {
    CatalogueName,
    RecordCriterion,
    RecordHolderSummary,
    RecordMetric,
    ReleaseRange,
  } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import {
    buildName,
    holderBuild,
    recordHref,
    recordMeasurements,
    titleScopesText,
  } from "./presentation";
  import type { Edition } from "./records-route";

  /**
   * A record as one row of a `List`, for the records a build or creator holds. It shows what
   * the data carries: the holder's thumbnail and name from a record summary, the headline
   * number when there are metrics, the scopes a build holds it in, and since when a build has
   * held it, or that it was lost.
   */
  type Props = {
    record: {
      record_id: number;
      catalogue_name: CatalogueName;
      edition: Edition;
      criterion?: RecordCriterion;
      metrics?: Record<string, RecordMetric>;
      holders?: RecordHolderSummary[];
      since?: string | null;
      until?: string | null;
      all_time?: boolean;
      aliases?: string[];
      releases?: ReleaseRange[];
      /** The release the row links to, or all-time when null or omitted. */
      release?: { version_id: number } | null;
    };
    /** The build lost this record, for a build's former records. */
    former?: boolean;
  };
  let { record, former = false }: Props = $props();
  const holders = $derived(record.holders ?? []);
  const measurements = $derived(
    record.criterion === undefined
      ? []
      : recordMeasurements({ criterion: record.criterion, metrics: record.metrics }).slice(0, 1),
  );
  const description = $derived.by(() => {
    if (holders.length > 0) return formatList(holders.map((holder) => buildName(holder)));
    const scopes = titleScopesText(record);
    return scopes === "" ? undefined : scopes;
  });
</script>

{#snippet thumbnail()}
  {#if holders[0]}
    <BuildPreview build={holderBuild(holders[0])} thumbnail="square" class="size-10 rounded-xs" />
  {/if}
{/snippet}
{#snippet status()}
  {#if former && record.since != null && record.until != null}
    <Text as="span" size="xs" tone="muted"
      >{m.recordHeldRange({ from: record.since, until: record.until })}</Text
    >
  {:else if former}
    <Text as="span" size="xs" tone="muted">{m.recordFormer()}</Text>
  {:else if record.since != null}
    <Text as="span" size="xs" tone="muted">{m.recordSince({ date: record.since })}</Text>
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
  meta={former || record.since != null ? status : undefined}
  trailing={measurements.length > 0 ? headline : undefined}
/>
