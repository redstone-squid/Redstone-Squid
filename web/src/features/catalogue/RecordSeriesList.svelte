<script lang="ts">
  import type {
    BuildKind,
    PublicBuildMention,
    RecordSeries,
    SeriesRecord,
  } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import {
    HOLDER_LIMIT,
    frontierTiebreak,
    holderBuild,
    metricValue,
    recordHref,
    recordMeasurements,
    seriesSizeLabel,
    timing,
  } from "./presentation";
  import type { RecordScope } from "./records-route";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * One criterion's records in a single card grid. A series is an outlined run of cards labelled
   * with its pattern and restrictions, smallest size first, and each card says its size, deciding
   * value and holder. A series that comes down to one card, as under a size filter, is a plain
   * card named after its record, so filtered pages fill the grid.
   *
   * A record gets a card per holder, up to `HOLDER_LIMIT` and then one counting the rest; a
   * frontier record gets a card per point. Every card links to its record.
   */
  type Props = { series: RecordSeries[]; recordScope?: RecordScope };
  let { series, recordScope }: Props = $props();

  type Slot = {
    key: string;
    record: SeriesRecord;
    holder?: PublicBuildMention;
    value?: ReturnType<typeof timing>[];
    note?: string;
  };

  function slots(record: SeriesRecord, kind: BuildKind): Slot[] {
    if (record.criterion === "frontier") {
      const points = record.frontier ?? [];
      if (points.length === 0) return [{ key: String(record.record_id), record }];
      // Every point of a size shares a time unit, so their times read alike.
      const unit = timeUnit(points.flatMap((point) => point.timings[0] ?? []));
      return points.map((point, index) => ({
        key: `${String(record.record_id)}:${String(index)}`,
        record,
        holder: point.holders[0],
        value: [
          point.volume === null
            ? m.recordFrontierUnknownVolume()
            : metricValue(point.volume, "blocks"),
          timing(point.timings[0] ?? null, unit),
        ],
        note: frontierTiebreak(kind, point, points[index - 1]).text,
      }));
    }
    const measured = recordMeasurements(record)[0]?.value;
    const value = measured === undefined ? undefined : [measured];
    const shared = record.holders.length > 1 ? m.recordsSeriesShared() : undefined;
    const holders: Slot[] = record.holders.slice(0, HOLDER_LIMIT).map((holder) => ({
      key: `${String(record.record_id)}:${String(holder.build_id)}`,
      record,
      holder,
      value,
      note: shared,
    }));
    const hidden = record.holders.length - HOLDER_LIMIT;
    if (hidden > 0)
      holders.push({
        key: `${String(record.record_id)}:more`,
        record,
        note: m.recordMoreHolders({ count: hidden }),
      });
    return holders.length > 0 ? holders : [{ key: String(record.record_id), record, value }];
  }

  const groups = $derived(
    series.map((group) => ({
      group,
      slots: group.records.flatMap((record) => slots(record, group.build_kind)),
    })),
  );
</script>

<!-- Two columns on a phone, so a long series isn't a column of large cards. The taller row gap
     leaves room for a run's label. -->
<Layout as="ul" pattern="grid" min="tile-pair" rowGap="lg">
  {#each groups as { group, slots: cards }, groupIndex (`${String(group.release?.version_id)}:${String(group.series_id)}`)}
    {#each cards as slot, slotIndex (slot.key)}
      {@const run = cards.length === 1 ? undefined : { index: slotIndex, length: cards.length }}
      <Card
        as="li"
        {run}
        runLabel={group.catalogue_name.inline}
        href={recordHref({ ...slot.record, edition: group.edition }, recordScope)}
        padding="sm"
      >
        {#snippet title()}{#if run === undefined}{slot.record.catalogue_name.inline}{:else}<span
              class="sr-only">{group.catalogue_name.inline},</span
            >
            {seriesSizeLabel(slot.record)}{/if}{/snippet}
        {#snippet media()}
          {#if slot.holder !== undefined}
            <BuildPreview
              build={holderBuild(slot.holder)}
              thumbnail="wide"
              priority={groupIndex === 0 && slotIndex === 0}
              class="w-full"
            />
          {/if}
        {/snippet}
        {#if slot.value !== undefined}
          <Text weight="semibold" numeric
            >{#each slot.value as part, index (index)}{index > 0
                ? " · "
                : ""}{#if typeof part === "object"}<Timestamp
                  {...part}
                />{:else}{part}{/if}{/each}</Text
          >
        {/if}
        {#if slot.note !== undefined}
          <Text size="xs" tone="muted">{slot.note}</Text>
        {/if}
        {#if slot.holder !== undefined}
          <RecordHolder holders={[holderBuild(slot.holder)]} linked={false} />
        {:else if slot.note === undefined}
          <Text size="sm" tone="muted">{m.recordNoneYet()}</Text>
        {/if}
      </Card>
    {/each}
  {/each}
</Layout>
