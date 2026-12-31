<script lang="ts">
  import type { Snippet } from "svelte";

  /**
   * The same facts about a few things side by side, a column each, such as builds that might be
   * the same. Values that differ stand out and the rest are muted. `header` heads a column and
   * `footer` ends it, such as with its actions. Scrolls sideways when the columns don't fit.
   */
  type Props = {
    label: string;
    columns: { id: string; label: string }[];
    /** `values` follow the order of `columns`; null shows `unknown`. */
    rows: { label: string; values: (string | null)[] }[];
    unknown: string;
    header?: Snippet<[column: string]>;
    footer?: Snippet<[column: string]>;
  };
  let { label, columns, rows, unknown, header, footer }: Props = $props();
</script>

<!-- A region that scrolls must be reachable from the keyboard. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
<div
  class="overflow-x-auto rounded-md border border-line bg-surface"
  role="region"
  aria-label={label}
  tabindex="0"
>
  <table class="w-full border-collapse text-start text-sm">
    <caption class="sr-only">{label}</caption>
    <thead>
      <tr class="border-b border-line">
        <td class="w-28 min-w-28"></td>
        {#each columns as column (column.id)}
          <th scope="col" class="min-w-44 p-3 text-start align-top font-normal"
            >{#if header}{@render header(column.id)}{:else}{column.label}{/if}</th
          >
        {/each}
      </tr>
    </thead>
    <tbody>
      {#each rows as row (row.label)}
        {@const differs = new Set(row.values).size > 1}
        <tr class="border-b border-line last:border-b-0">
          <th scope="row" class="px-3 py-2 text-start align-top font-normal text-fg-muted"
            >{row.label}</th
          >
          {#each columns as column, index (column.id)}
            <td
              class={[
                "px-3 py-2 align-top wrap-anywhere",
                differs ? "font-semibold text-fg" : "text-fg-muted",
              ]}>{row.values[index] ?? unknown}</td
            >
          {/each}
        </tr>
      {/each}
    </tbody>
    {#if footer}
      <tfoot>
        <tr class="border-t border-line">
          <td></td>
          {#each columns as column (column.id)}<td class="p-3 align-top"
              >{@render footer(column.id)}</td
            >{/each}
        </tr>
      </tfoot>
    {/if}
  </table>
</div>
