<script lang="ts">
  type Row = { label: string; before: string | null; after: string | null };

  /**
   * Changed values, one per line, each with what it said before struck through. More compact than
   * `Diff`, for a timeline or sidebar. A row with neither value only says that it changed.
   */
  type Props = { rows: Row[]; labels: { changed: string; removed: string } };
  let { rows, labels }: Props = $props();
</script>

<dl class="grid gap-1 text-sm">
  {#each rows as row (row.label)}
    <div class="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-3">
      <dt class="text-fg-muted">{row.label}</dt>
      <dd class="wrap-anywhere whitespace-pre-line">
        {#if row.before === null && row.after === null}
          {labels.changed}
        {:else}
          {#if row.before !== null}<s class="text-fg-muted">{row.before}</s>{/if}
          {row.after ?? labels.removed}
        {/if}
      </dd>
    </div>
  {/each}
</dl>
