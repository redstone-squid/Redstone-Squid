<script lang="ts">
  import type { PublicRecordSummary } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn } from "@/ui/table/types";
  import {
    frontierTiebreak,
    holderBuild,
    metricValue,
    recordHref,
    recordMeasurements,
    seriesSizeLabel,
    tableLabels,
    timing,
    valueText,
  } from "./presentation";
  import RecordHolder from "./RecordHolder.svelte";
  import type { RecordScope } from "./records-route";

  /**
   * One criterion's records as a grid of series: one row per pattern and its restrictions, and
   * one column per size on the page, smallest first, so a row reads as the pattern growing.
   * `records` lists each series' records together. A size the series has no record at leaves
   * its cell empty. A frontier cell lists every point, smallest first.
   */
  type Props = { records: PublicRecordSummary[]; caption: string; recordScope?: RecordScope };
  let { records, caption, recordScope }: Props = $props();

  type Series = {
    series_id: number;
    name: PublicRecordSummary["series_name"];
    records: Map<string, PublicRecordSummary>;
  };

  // Doors compare by width, height, then depth; extenders by length.
  const size = ({ door_opening: opening, length }: PublicRecordSummary) =>
    opening != null ? [opening.width, opening.height, opening.depth] : [length ?? 0];
  const sizeKey = (record: PublicRecordSummary) => size(record).join("x");

  const series = $derived(
    [...Map.groupBy(records, (record) => record.series_id)].flatMap(
      ([series_id, [first, ...rest]]): Series[] =>
        first === undefined
          ? []
          : [
              {
                series_id,
                name: first.series_name,
                records: new Map([first, ...rest].map((record) => [sizeKey(record), record])),
              },
            ],
    ),
  );
  const sizes = $derived(
    new Map(records.map((record) => [sizeKey(record), record]))
      .values()
      .toArray()
      .toSorted((a, b) => {
        const [left, right] = [size(a), size(b)];
        const differs = left.findIndex((value, index) => value !== right[index]);
        return differs === -1 ? 0 : (left[differs] ?? 0) - (right[differs] ?? 0);
      }),
  );
  const value = (record: PublicRecordSummary) => recordMeasurements(record)[0]?.value ?? null;

  const columns = $derived<DataTableColumn<Series>[]>([
    {
      id: "series",
      header: m.recordsSeriesPattern(),
      value: (row) => row.name.formal.first_line,
      width: "lg",
    },
    ...sizes.map((record) => ({
      id: sizeKey(record),
      header: seriesSizeLabel(record),
      value: (row: Series) => {
        const listed = row.records.get(sizeKey(record));
        const shown = listed === undefined ? null : value(listed);
        return shown === null ? null : valueText(shown);
      },
      width: "md" as const,
    })),
  ]);
</script>

<DataTable
  {caption}
  captionHidden
  {columns}
  rows={series}
  getRowId={(row) => String(row.series_id)}
  labels={tableLabels()}
>
  {#snippet cell(row, column)}
    {#if column.id === "series"}
      <span class="grid">
        <span>{row.name.formal.first_line}</span>
        {#if row.name.formal.second_line}<Text as="span" size="xs" tone="muted"
            >{row.name.formal.second_line}</Text
          >{/if}
      </span>
    {:else}
      {@const record = row.records.get(column.id)}
      {#if record !== undefined}
        {@const points = record.frontier?.points ?? []}
        {#if record.criterion === "frontier" && points.length > 0}
          <!-- Every point of a size shares a time unit, so their times read alike. -->
          {@const unit = timeUnit(points.flatMap((point) => point.timings[0] ?? []))}
          <Layout as="ol" pattern="stack" gap="xs">
            {#each points as point, index (index)}
              {@const time = timing(point.timings[0] ?? null, unit)}
              {@const tiebreak = frontierTiebreak(record.build_kind, point, points[index - 1]).text}
              <Layout as="li" pattern="stack" gap="2xs">
                <Link href={recordHref(record, recordScope)} variant="standalone"
                  >{point.volume === null
                    ? m.recordFrontierUnknownVolume()
                    : metricValue(point.volume, "blocks")}
                  ·
                  {#if typeof time === "object"}<Timestamp {...time} />{:else}{time}{/if}</Link
                >
                {#if tiebreak !== undefined}
                  <Text as="span" size="xs" tone="muted">{tiebreak}</Text>
                {/if}
                <RecordHolder
                  holders={record.holders
                    .filter((holder) => point.holder_ids.includes(holder.build_id))
                    .map(holderBuild)}
                />
              </Layout>
            {/each}
          </Layout>
        {:else}
          {@const shown = value(record)}
          <Layout pattern="stack" gap="2xs">
            <Link href={recordHref(record, recordScope)} variant="standalone"
              >{#if shown !== null && typeof shown === "object"}<Timestamp
                  {...shown}
                />{:else}{shown ?? seriesSizeLabel(record)}{/if}</Link
            >
            {#if record.holders.length > 0}
              <RecordHolder holders={record.holders.map(holderBuild)} />
            {:else}
              <Text as="span" size="sm" tone="muted">{m.recordNoneYet()}</Text>
            {/if}
          </Layout>
        {/if}
      {/if}
    {/if}
  {/snippet}
</DataTable>
