<script lang="ts">
  import type { Snippet } from "svelte";

  /** `EditableRow`s: facts about one thing, each of which is changed where it is read. */
  let { children }: { children: Snippet } = $props();
</script>

<dl class="divide-y divide-line rounded-md border border-line bg-surface">
  {@render children()}
</dl>
