<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import FieldTable from "@/ui/forms/FieldTable.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { MeasuredRow } from "./corrections";

  /** The fields that correct a build's measurements. `values` is what a refused form had entered. */
  let { rows, values }: { rows: MeasuredRow[]; values?: Record<string, string> } = $props();
  const units = { blocks: m.draftUnitBlocks, game_ticks: m.draftUnitGameTicks };
</script>

<FieldTable
  label={m.submissionMeasurements()}
  columns={[{ id: "value", label: m.submissionMeasurements() }]}
  rows={rows.map(({ label }) => ({ id: label, label, cells: ["value"] }))}
>
  {#snippet cell(label)}
    {@const row = rows.find((item) => item.label === label)}
    <Layout pattern="cluster" gap="2xs" wrap={false}>
      {#each row?.fields ?? [] as field, index (field.name)}
        {#if index > 0}<span class="text-fg-muted" aria-hidden="true">×</span>{/if}
        <div class="min-w-0 flex-1">
          <TextField
            size="sm"
            width="full"
            name={field.name}
            label={field.label}
            labelVisibility="hidden"
            inputmode="numeric"
            autocomplete="off"
            suffix={row?.unit === undefined ? undefined : units[row.unit]()}
            value={values?.[field.name] ?? field.value?.toString() ?? ""}
          />
        </div>
      {/each}
    </Layout>
  {/snippet}
</FieldTable>
