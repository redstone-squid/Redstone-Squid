<script lang="ts" module>
  import type { PublicBuildSummary, VolumeRange } from "@/generated/types.gen";

  /** The door with a record at one size or a range of them. */
  export type DoorSizeRow = {
    id: string;
    sizes: string;
    /** What narrows the sizes, one line each. */
    limits?: string[];
    /** The record at this size, when the row is a single one. */
    href?: string;
    volume: VolumeRange | null;
    holders: PublicBuildSummary[];
    /** Marks the size of the page the table is on. */
    current?: boolean;
  };
</script>

<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn } from "@/ui/table/types";
  import { tableLabels } from "@/features/catalogue/tables";
  import RecordHolder from "./RecordHolder.svelte";

  /** Smallest doors by size: how big each one is and who holds it. `caption` is for screen readers. */
  type Props = { rows: DoorSizeRow[]; caption: string };
  let { rows, caption }: Props = $props();

  function volumeText(volume: VolumeRange | null): string | null {
    if (volume === null) return null;
    const { minimum, maximum } = volume;
    if (maximum === null) return m.recordsSpanFrom({ size: m.buildBlocks({ count: minimum }) });
    return minimum === maximum
      ? m.buildBlocks({ count: minimum })
      : m.recordsVolumeBetween({ minimum, maximum });
  }
  const columns: DataTableColumn<DoorSizeRow>[] = $derived([
    { id: "sizes", header: m.doorOpeningLabel(), value: (row: DoorSizeRow) => row.sizes },
    {
      id: "volume",
      header: m.catalogueVolume(),
      value: (row: DoorSizeRow) => volumeText(row.volume),
    },
    { id: "record", header: m.recordHolders(), value: () => null },
  ]);
</script>

<DataTable
  {caption}
  captionHidden
  density="compact"
  {columns}
  {rows}
  getRowId={(row) => row.id}
  labels={tableLabels()}
>
  {#snippet cell(row, column)}
    {#if column.id === "sizes"}
      <Layout pattern="stack" gap="2xs">
        {#if row.href !== undefined && row.current !== true}
          <Link href={row.href}>{row.sizes}</Link>
        {:else}
          {row.sizes}
        {/if}
        {#if row.current}
          <Text as="span" size="xs" tone="muted">{m.recordsRegionThisRecord()}</Text>
        {/if}
        {#each row.limits ?? [] as limit, index (index)}
          <Text as="span" size="xs" tone="muted">{limit}</Text>
        {/each}
      </Layout>
    {:else if column.id === "volume"}
      {column.value(row) ?? "—"}
    {:else if row.holders.length > 0}
      <RecordHolder holders={row.holders} />
    {:else}
      <Text as="span" size="sm" tone="muted">{m.recordsRegionNoHolder()}</Text>
    {/if}
  {/snippet}
</DataTable>
