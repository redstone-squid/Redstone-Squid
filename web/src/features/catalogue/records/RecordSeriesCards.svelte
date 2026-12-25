<script lang="ts">
  import type { PublicRecordSummary } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import { HOLDER_LIMIT, frontierTiebreak, recordHref, seriesSizeLabel } from "./presentation";
  import { holderBuild } from "@/features/catalogue/builds/presentation";
  import { metricValue, recordMeasurements, timing } from "@/features/catalogue/measurements";
  import RecordHolder from "./RecordHolder.svelte";
  import type { RecordScope } from "./records-route";

  /**
   * One criterion's records as cards, a series' sizes together under the pattern's name,
   * smallest first. A series with one record on the page needs no heading, so its card names
   * the whole category and sits in a grid with the other lone records.
   *
   * A shared record gets a card per holder, and a frontier record a card per point, outlined
   * together as one run. Every card links to its record.
   */
  type Props = { records: PublicRecordSummary[]; recordScope?: RecordScope };
  let { records, recordScope }: Props = $props();

  // A run of series on the page: one with several sizes under its heading, or lone records.
  type Block = { series?: PublicRecordSummary["series_name"]; records: PublicRecordSummary[] };

  const blocks = $derived(
    Map.groupBy(records, (record) => record.series_id)
      .values()
      .reduce<Block[]>((blocks, group) => {
        const last = blocks.at(-1);
        const [first] = group;
        if (group.length > 1 && first !== undefined)
          return [...blocks, { series: first.series_name, records: group }];
        if (last !== undefined && last.series === undefined) last.records.push(...group);
        else blocks.push({ records: [...group] });
        return blocks;
      }, []),
  );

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
        const time = timing(point.timings[0] ?? null, unit);
        const volume =
          point.volume === null
            ? m.recordFrontierUnknownVolume()
            : metricValue(point.volume, "blocks");
        return {
          key: `point-${String(index)}`,
          title: `${volume} · ${typeof time === "object" ? time.label : time}`,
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

{#snippet cards(block: Block, blockIndex: number)}
  <!-- Two columns on a phone; the taller row gap leaves room for a run's label. -->
  <Layout as="ul" pattern="grid" min="tile-pair" rowGap="lg">
    {#each block.records as record, recordIndex (record.record_id)}
      {@const name =
        block.series === undefined
          ? record.category_name.formal.first_line
          : seriesSizeLabel(record)}
      {@const value = recordMeasurements(record)[0]?.value}
      {@const recordSlots = slots(record)}
      {#each recordSlots as slot, slotIndex (slot.key)}
        {@const holder = slot.holders[0]}
        {@const run = runOf(slotIndex, recordSlots.length)}
        <Card
          as="li"
          {run}
          runLabel={record.criterion === "frontier" ? name : m.recordsSeriesShared()}
          headingLevel={block.series === undefined ? 2 : 3}
          title={run !== undefined && record.criterion === "frontier" ? (slot.title ?? name) : name}
          href={recordHref(record, recordScope)}
          padding="sm"
        >
          {#snippet media()}
            {#if holder !== undefined}
              <BuildPreview
                build={holderBuild(holder)}
                thumbnail="wide"
                priority={blockIndex === 0 && recordIndex === 0 && slotIndex === 0}
                class="w-full"
              />
            {/if}
          {/snippet}
          {#if block.series === undefined && record.category_name.formal.second_line}
            <Text size="xs" tone="muted">{record.category_name.formal.second_line}</Text>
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
{/snippet}

<Layout pattern="stack" gap="xl">
  {#each blocks as block, blockIndex (block.records[0]?.record_id)}
    {#if block.series === undefined}
      {@render cards(block, blockIndex)}
    {:else}
      <Section
        title={block.series.formal.first_line}
        description={block.series.formal.second_line ?? undefined}
      >
        {@render cards(block, blockIndex)}
      </Section>
    {/if}
  {/each}
</Layout>
