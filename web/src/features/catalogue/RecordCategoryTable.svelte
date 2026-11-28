<script lang="ts">
  import type {
    PublicRecordSummary,
    RecordCategorySummary,
    RecordCriterion,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { recordCriterionLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn } from "@/ui/table/types";
  import BuildMention from "./BuildMention.svelte";
  import { holderBuild, recordHref, recordMeasurements, tableLabels } from "./presentation";
  import { CRITERION_COLUMNS } from "./records-route";

  /**
   * Record categories as a grid: one row per category and one column per criterion, each
   * cell showing that record's deciding value and holders. `criteria` names the columns, so
   * they stay put while paging; a category without a criterion leaves its cell empty.
   */
  type Props = {
    categories: RecordCategorySummary[];
    criteria: RecordCriterion[];
    caption: string;
  };
  let { categories, criteria, caption }: Props = $props();

  const recordFor = (category: RecordCategorySummary, criterion: string) =>
    category.records.find((record) => record.criterion === criterion);
  const value = (record: PublicRecordSummary | undefined) =>
    record === undefined ? null : (recordMeasurements(record)[0]?.value ?? null);

  const columns = $derived<DataTableColumn<RecordCategorySummary>[]>([
    {
      id: "category",
      header: m.recordsCategory(),
      value: (category) => category.catalogue_name.formal.first_line,
      width: "lg",
    },
    ...CRITERION_COLUMNS.filter((criterion) => criteria.includes(criterion)).map((criterion) => ({
      id: criterion,
      header: recordCriterionLabel(criterion),
      value: (category: RecordCategorySummary) => value(recordFor(category, criterion)),
      width: "md" as const,
    })),
  ]);
</script>

<DataTable
  {caption}
  captionHidden
  {columns}
  rows={categories}
  getRowId={(category) => category.category_key}
  labels={tableLabels()}
>
  {#snippet cell(category, column)}
    {#if column.id === "category"}
      <span class="grid">
        <span>{category.catalogue_name.formal.first_line}</span>
        {#if category.catalogue_name.formal.second_line}<Text as="span" size="xs" tone="muted"
            >{category.catalogue_name.formal.second_line}</Text
          >{/if}
      </span>
    {:else}
      {@const record = recordFor(category, column.id)}
      {#if record !== undefined}
        <Layout pattern="stack" gap="2xs">
          <Link href={recordHref(record)} variant="standalone"
            >{value(record) ?? recordCriterionLabel(record.criterion)}</Link
          >
          {#each record.holders as holder (holder.build_id)}
            <BuildMention build={holderBuild(holder)} />
          {:else}
            <Text as="span" size="sm" tone="muted">{m.recordNoneYet()}</Text>
          {/each}
        </Layout>
      {/if}
    {/if}
  {/snippet}
</DataTable>
