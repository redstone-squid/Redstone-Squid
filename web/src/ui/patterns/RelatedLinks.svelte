<script lang="ts">
  import { cn } from "@/ui/cn";
  import Icon from "@/ui/content/Icon.svelte";
  import type { RelatedLink } from "./related-links";

  /**
   * Links to a page's related records, such as a build's versions or a creator's records held,
   * as a row of links under the `PageHeader`, each with its count when one is known. A screen shows the
   * same items in the same order whatever the data, so a zero count still renders; leave an item
   * out only on pages where it can never apply. Keep labels to one or two words ("versions", "past holders");
   * the page already says what they relate to. Verbs belong in the `PageHeader` actions.
   */
  type Props = {
    items: RelatedLink[];
    /** The navigation landmark's name, distinct from other navigation on the page. */
    label: string;
    class?: string;
  };
  let { items, label, class: className }: Props = $props();
</script>

<nav aria-label={label} class={cn("min-w-0 print:hidden", className)}>
  <ul class="flex flex-wrap gap-x-5 gap-y-1">
    {#each items as item (item.href)}
      <li class="flex min-w-0">
        <a
          href={item.href}
          class="group relative flex min-h-control-sm min-w-0 items-center gap-1.5 rounded-xs text-sm font-medium text-fg no-underline hover:underline pointer-coarse:hit-area"
        >
          {#if item.icon}
            <span class="flex text-fg-muted group-hover:text-fg"><Icon icon={item.icon} /></span>
          {/if}
          <span class="min-w-0 wrap-break-word">{item.label}</span>
          {#if item.count !== undefined}
            <!-- The whitespace before the count keeps "versions 3" apart in the link's name. -->
            <span class="shrink-0 rounded-xs bg-surface-muted px-1.5 tabular-nums"
              >{item.count}</span
            >
          {/if}
        </a>
      </li>
    {/each}
  </ul>
</nav>
