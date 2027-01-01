<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import { cn } from "@/ui/cn";

  /**
   * Shortcuts to common values of the filters above them: small links that each add a value, or
   * take it off while `current`. They combine, unlike a `SegmentedControl`'s choices. Keep them
   * quieter than the filters themselves, which show everything that is set. In a narrow
   * `FilterBar` they stay on one line that scrolls sideways.
   */
  type Props = { label: string; items: { label: string; href: string; current: boolean }[] };
  let { label, items }: Props = $props();
</script>

<nav
  aria-label={label}
  class="-m-1.5 flex min-w-0 basis-[calc(100%+0.75rem)] items-center gap-1.5 overflow-x-auto p-1.5 text-xs @xl:flex-wrap @xl:overflow-visible"
>
  <span class="shrink-0 text-fg-muted" aria-hidden="true">{label}</span>
  <ul class="contents">
    {#each items as item (item.label)}
      <li class="shrink-0">
        <a
          href={item.href}
          aria-current={item.current ? "true" : undefined}
          class={cn(
            "relative flex min-h-6.5 items-center gap-1 rounded-full px-2.5 font-medium text-fg no-underline focus-visible:outline-3 focus-visible:outline-focus pointer-coarse:hit-area pointer-coarse:min-h-8",
            item.current ? "forced-highlight bg-selected" : "bg-surface-muted hover:bg-selected",
          )}
          >{#if item.current}<Check
              class="size-3.5 shrink-0"
              aria-hidden="true"
            />{/if}{item.label}</a
        >
      </li>
    {/each}
  </ul>
</nav>
