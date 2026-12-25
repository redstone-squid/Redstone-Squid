<script lang="ts">
  import type { PublicRecordSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildKindLabel, versionScopeLabel } from "@/locales/vocabulary.gen";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn, DataTableSort, SortDirection } from "@/ui/table/types";
  import BuildMention from "@/features/catalogue/builds/BuildMention.svelte";
  import { buildTitle, holderBuild } from "@/features/catalogue/builds/presentation";
  import { recordHref } from "./presentation";
  import { recordMeasurements, valueText } from "@/features/catalogue/measurements";
  import { releaseNumber } from "@/features/catalogue/releases";
  import { tableLabels } from "@/features/catalogue/tables";

  /**
   * Records as a scannable leaderboard: each record's deciding number, holder, and since when
   * it has been held. Sorting and hidden columns are links the page answers: the sort keys
   * are `title` and `since`, matching the API's `title` and `recently_changed`.
   */
  type Props = {
    records: PublicRecordSummary[];
    caption: string;
    captionHidden?: boolean;
    sort?: DataTableSort;
    sortHref?: (key: string, direction: SortDirection) => string;
    hidden?: string[];
    visibilityHref?: (hidden: string[]) => string;
  };
  let {
    records,
    caption,
    captionHidden = false,
    sort = null,
    sortHref,
    hidden = [],
    visibilityHref,
  }: Props = $props();

  const columns: DataTableColumn<PublicRecordSummary>[] = [
    {
      id: "record",
      header: m.catalogueRecord(),
      value: (record) => record.catalogue_name.formal.first_line,
      sortKey: "title",
      width: "lg",
    },
    {
      id: "value",
      header: m.catalogueRecordValue(),
      value: (record) => {
        const value = recordMeasurements(record)[0]?.value;
        return value === undefined ? null : valueText(value);
      },
      numeric: true,
    },
    {
      id: "holder",
      header: m.catalogueBuild(),
      value: (record) => record.holders.map(buildTitle).join(", "),
      width: "md",
    },
    {
      id: "since",
      header: m.catalogueRecordSince(),
      value: (record) =>
        record.holder_since != null ? m.catalogueDate({ date: record.holder_since }) : null,
      sortKey: "since",
      width: "sm",
      hideable: true,
    },
    {
      id: "kind",
      header: m.recordBuildKind(),
      value: (record) => buildKindLabel(record.build_kind),
      hideable: true,
    },
    {
      id: "versions",
      header: m.recordVersionScope(),
      value: (record) =>
        record.release ? releaseNumber(record.release) : versionScopeLabel("all_time"),
      hideable: true,
    },
  ];
</script>

<DataTable
  {caption}
  {captionHidden}
  {columns}
  rows={records}
  getRowId={(record) => String(record.record_id)}
  rowHref={recordHref}
  {sort}
  {sortHref}
  {hidden}
  {visibilityHref}
  labels={tableLabels()}
>
  {#snippet cell(record, column)}
    {#if column.id === "record"}
      <span class="grid">
        <span>{record.catalogue_name.formal.first_line}</span>
        {#if record.catalogue_name.formal.second_line}<Text as="span" size="xs" tone="muted"
            >{record.catalogue_name.formal.second_line}</Text
          >{/if}
      </span>
    {:else if column.id === "holder"}
      {#if record.holders.length > 0}
        <Layout pattern="stack" gap="2xs">
          {#each record.holders as holder (holder.build_id)}
            <BuildMention build={holderBuild(holder)} />
          {/each}
        </Layout>
      {:else}
        <Text as="span" size="sm" tone="muted">{m.recordNoneYet()}</Text>
      {/if}
    {:else if column.id === "value"}
      {@const value = recordMeasurements(record)[0]?.value}
      {#if typeof value === "object"}<Timestamp {...value} />{:else}{value ?? ""}{/if}
    {:else}
      {column.value(record) ?? ""}
    {/if}
  {/snippet}
  {#snippet empty()}
    <EmptyState title={m.recordsEmpty()} />
  {/snippet}
</DataTable>
