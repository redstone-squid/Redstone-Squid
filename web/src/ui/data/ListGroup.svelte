<script lang="ts">
  import type { Snippet } from "svelte";

  /** Labelled rows within a `List`, so a few short groups share one box. */
  let { label, children }: { label: string; children: Snippet } = $props();
  const id = $props.id();
</script>

<li class="grid min-w-0">
  <h3
    {id}
    class="border-b border-line bg-surface-muted px-4 py-1.5 text-xs font-semibold text-fg-muted"
  >
    {label}
  </h3>
  <ul aria-labelledby={id} class="grid min-w-0 list-none divide-y divide-line">
    {@render children()}
  </ul>
</li>
