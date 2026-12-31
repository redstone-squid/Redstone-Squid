<script lang="ts">
  import FieldHelp from "./FieldHelp.svelte";
  import type { FieldHelp as Help } from "./field";
  import type { Snippet } from "svelte";

  /**
   * Fields laid out as a table, such as a door's timings with a row per kind of timing and a
   * column per movement. Each row lists the columns it has a field in, and `cell` renders that
   * field. The headers are visual, so give each field its own full label with
   * `labelVisibility="hidden"`.
   *
   * Too narrow for the columns, measured on the table itself, each row becomes a heading with
   * its fields stacked under it, each captioned with its column. A single column needs no
   * header and stays beside its rows.
   */
  type Props = {
    label: string;
    columns: { id: string; label: string }[];
    rows: { id: string; label: string; help?: Help; cells: string[] }[];
    cell: Snippet<[row: string, column: string]>;
  };
  let { label, columns, rows, cell }: Props = $props();
  const single = $derived(columns.length === 1);
</script>

<div class="@container">
  <table class={["w-full table-fixed border-collapse", !single && "@max-md:block"]}>
    <caption class="sr-only">{label}</caption>
    <colgroup><col class="w-28" /><col span={columns.length} /></colgroup>
    {#if !single}
      <thead class="@max-md:hidden">
        <tr>
          <td class="pb-1"></td>
          {#each columns as column (column.id)}
            <th scope="col" class="ps-3 pb-1 text-start text-sm font-semibold text-fg"
              >{column.label}</th
            >
          {/each}
        </tr>
      </thead>
    {/if}
    <tbody class={single ? undefined : "@max-md:grid @max-md:gap-4"}>
      {#each rows as row (row.id)}
        <tr class={single ? undefined : "@max-md:grid @max-md:gap-2"}>
          <th
            scope="row"
            class={[
              "py-1 text-start align-middle text-sm text-fg",
              single ? "font-normal text-fg-muted" : "font-semibold",
            ]}>{row.label} <FieldHelp help={row.help} /></th
          >
          {#each columns as column (column.id)}
            <td
              class={[
                "min-w-0 py-1 ps-3 align-top",
                !single && "@max-md:grid @max-md:gap-1 @max-md:ps-0",
                !row.cells.includes(column.id) && "@max-md:hidden",
              ]}
            >
              {#if row.cells.includes(column.id)}
                {#if !single}<span class="text-sm text-fg-muted @md:hidden" aria-hidden="true"
                    >{column.label}</span
                  >{/if}
                {@render cell(row.id, column.id)}
              {/if}
            </td>
          {/each}
        </tr>
      {/each}
    </tbody>
  </table>
</div>
