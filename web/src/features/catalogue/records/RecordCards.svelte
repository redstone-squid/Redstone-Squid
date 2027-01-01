<script lang="ts">
  import type { CatalogueName, FormalHeading, PublicRecordSummary } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import {
    HOLDER_LIMIT,
    frontierTiebreak,
    recordHref,
    seriesSizeLabel,
    timingMethods,
  } from "./presentation";
  import { holderBuild } from "@/features/catalogue/builds/presentation";
  import {
    frontierTiming,
    metricValue,
    recordMeasurements,
  } from "@/features/catalogue/measurements";
  import RecordHolder from "./RecordHolder.svelte";
  import type { RecordScope } from "./records-route";

  /**
   * One criterion's records as cards: preview, name, value and creators. `sized` cards go under
   * a heading that names the rest, so they only say their size. A `strip` is one row that
   * scrolls sideways when it doesn't fit.
   *
   * A shared record gets a card per holder, and a frontier record a card per point, outlined
   * together as one run. Every card links to its record.
   */
  type Props = {
    records: PublicRecordSummary[];
    recordScope?: RecordScope;
    sized?: boolean;
    strip?: boolean;
    headingLevel?: 2 | 3 | 4;
    names?: (name: CatalogueName) => FormalHeading;
    /** Whether the first card is likely the page's largest image. */
    priority?: boolean;
  };
  let {
    records,
    recordScope,
    sized = false,
    strip = false,
    headingLevel = 3,
    names = (name) => name.formal,
    priority = false,
  }: Props = $props();

  type Slot = {
    key: string;
    title: string | null;
    holders: PublicRecordSummary["holders"];
    note?: string;
    more?: number;
  };

  // The cards for one record: a holder each when shared, a point each on a frontier.
  const slots = (record: PublicRecordSummary): Slot[] => {
    const points = record.frontier?.points ?? [];
    if (record.criterion === "frontier" && points.length > 0) {
      const unit = timeUnit(points.flatMap((point) => point.timings[0] ?? []));
      return points.map((point, index) => {
        const time = point.timings[0];
        const volume =
          point.volume === null
            ? m.recordFrontierUnknownVolume()
            : metricValue(point.volume, "blocks");
        return {
          key: `point-${String(index)}`,
          title: `${volume} · ${time == null ? m.buildTimingUnknown() : frontierTiming(timingMethods(record.build_kind)[0], time, unit)}`,
          note: frontierTiebreak(record.build_kind, point, points[index - 1]).text,
          holders: record.holders.filter((holder) => point.holder_ids.includes(holder.build_id)),
        };
      });
    }
    if (record.holders.length <= 1) return [{ key: "only", title: null, holders: record.holders }];
    const hidden = record.holders.length - HOLDER_LIMIT;
    return [
      ...record.holders
        .slice(0, HOLDER_LIMIT)
        .map((holder) => ({ key: String(holder.build_id), title: null, holders: [holder] })),
      ...(hidden > 0 ? [{ key: "more", title: null, holders: [], more: hidden }] : []),
    ];
  };

  const runOf = (index: number, length: number) =>
    length < 2 ? undefined : index === 0 ? "first" : index === length - 1 ? "last" : "middle";
</script>

<!-- Two columns on a phone; the taller row gap leaves room for a run's label. -->
<Layout as="ul" pattern={strip ? "strip" : "grid"} min="tile-pair" rowGap="lg">
  {#each records as record, recordIndex (record.record_id)}
    {@const full = names(record.category_name)}
    {@const name = sized ? seriesSizeLabel(record) : full.first_line}
    {@const value = recordMeasurements(record)[0]?.value}
    {@const recordSlots = slots(record)}
    {#each recordSlots as slot, slotIndex (slot.key)}
      {@const holder = slot.holders[0]}
      {@const run = runOf(slotIndex, recordSlots.length)}
      <Card
        as="li"
        {run}
        runLabel={record.criterion === "frontier" ? name : m.recordsSeriesShared()}
        {headingLevel}
        title={run !== undefined && record.criterion === "frontier" ? (slot.title ?? name) : name}
        href={recordHref(record, recordScope)}
        padding="sm"
      >
        {#snippet media()}
          {#if holder !== undefined}
            <BuildPreview
              build={holderBuild(holder)}
              thumbnail="wide"
              priority={priority && recordIndex === 0 && slotIndex === 0}
              class="w-full"
            />
          {/if}
        {/snippet}
        {#if !sized && full.second_line}
          <Text size="xs" tone="muted">{full.second_line}</Text>
        {/if}
        {#if slot.more !== undefined}
          <Text size="sm" tone="muted">{m.recordMoreHolders({ count: slot.more })}</Text>
        {:else}
          {#if record.criterion === "frontier"}
            {#if run === undefined && slot.title !== null}
              <Text weight="semibold" numeric>{slot.title}</Text>
            {/if}
            {#if slot.note !== undefined}<Text size="xs" tone="muted">{slot.note}</Text>{/if}
          {:else if value !== undefined}
            <Text weight="semibold" numeric
              >{#if typeof value === "object"}<Timestamp {...value} />{:else}{value}{/if}</Text
            >
          {/if}
          {#if slot.holders.length > 0}
            <RecordHolder holders={slot.holders.map(holderBuild)} linked={false} />
          {:else}
            <Text size="sm" tone="muted">{m.recordNoneYet()}</Text>
          {/if}
        {/if}
      </Card>
    {/each}
  {/each}
</Layout>
