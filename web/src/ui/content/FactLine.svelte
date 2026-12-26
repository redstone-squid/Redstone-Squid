<script lang="ts">
  import type { LucideIcon } from "@lucide/svelte";
  import type { Snippet } from "svelte";

  /**
   * One or two facts on a line of their own, such as the server that hosts a build: an icon, a
   * `label`, and the facts as children. More facts go in a `DescriptionList`.
   */
  type Props = { icon: LucideIcon; label: string; children: Snippet };
  let { icon: Icon, label, children }: Props = $props();
</script>

<div class="flex min-w-0 gap-2 text-sm">
  <Icon class="mt-0.5 size-4 shrink-0 text-fg-muted" aria-hidden="true" />
  <div class="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1 wrap-anywhere">
    <span class="text-fg-muted">{label}</span>
    {@render children()}
  </div>
</div>
