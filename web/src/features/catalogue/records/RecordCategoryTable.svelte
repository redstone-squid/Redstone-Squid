<script lang="ts">
  import type {
    CatalogueName,
    FormalHeading,
    PublicRecordSummary,
    RecordCriterion,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn } from "@/ui/table/types";
  import { holderBuild } from "@/features/catalogue/builds/presentation";
  import { criterionName, recordHref } from "./presentation";
  import { recordMeasurements, valueText } from "@/features/catalogue/measurements";
  import { tableLabels } from "@/features/catalogue/tables";
  import RecordHolder from "./RecordHolder.svelte";
  import { CRITERION_COLUMNS, type RecordScope } from "./records-route";

  /**
   * Records as a grid of categories: one row per category and one column per criterion, each
   * cell showing that record's deciding value and holder. `records` lists each category's
   * records together. `criteria` names the columns, so they stay put while paging; a category
   * without a criterion leaves its cell empty.
   */
  type Props = {
    records: PublicRecordSummary[];
    criteria: RecordCriterion[];
    caption: string;
    recordScope?: RecordScope;
    /** Rewords the catalogue's names. */
    names?: (name: CatalogueName) => FormalHeading;
  };
  let { records, criteria, caption, recordScope, names = (name) => name.formal }: Props = $props();

  type Category = {
    category_id: number;
    name: FormalHeading;
    records: PublicRecordSummary[];
  };
  const categories = $derived(
    [...Map.groupBy(records, (record) => record.category_id)].flatMap(
      ([category_id, members]): Category[] =>
        members[0] === undefined
          ? []
          : [{ category_id, name: names(members[0].category_name), records: members }],
    ),
  );
  const recordFor = (category: Category, criterion: string) =>
    category.records.find((record) => record.criterion === criterion);
  const value = (record: PublicRecordSummary | undefined) =>
    record === undefined ? null : (recordMeasurements(record)[0]?.value ?? null);

  const columns = $derived<DataTableColumn<Category>[]>([
    {
      id: "category",
      header: m.recordsCategory(),
      value: (category) => category.name.first_line,
      width: "lg",
    },
    ...CRITERION_COLUMNS.filter((criterion) => criteria.includes(criterion)).map((criterion) => ({
      id: criterion,
      header: criterionName(criterion),
      value: (category: Category) => {
        const shown = value(recordFor(category, criterion));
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
  rows={categories}
  getRowId={(category) => String(category.category_id)}
  labels={tableLabels()}
>
  {#snippet cell(category, column)}
    {#if column.id === "category"}
      <span class="grid">
        <span>{category.name.first_line}</span>
        {#if category.name.second_line}<Text as="span" size="xs" tone="muted"
            >{category.name.second_line}</Text
          >{/if}
      </span>
    {:else}
      {@const record = recordFor(category, column.id)}
      {#if record !== undefined}
        {@const shown = value(record)}
        <Layout pattern="stack" gap="2xs">
          <Link href={recordHref(record, recordScope)} variant="standalone" data-row-link
            >{#if shown !== null && typeof shown === "object"}<Timestamp
                {...shown}
              />{:else}{shown ?? criterionName(record.criterion)}{/if}</Link
          >
          {#if record.holders.length > 0}
            <RecordHolder holders={record.holders.map(holderBuild)} />
          {:else}
            <Text as="span" size="sm" tone="muted">{m.recordNoneYet()}</Text>
          {/if}
        </Layout>
      {/if}
    {/if}
  {/snippet}
</DataTable>
