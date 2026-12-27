<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Plus from "@lucide/svelte/icons/plus";
  import { cn } from "@/ui/cn";

  /**
   * One-click filters that combine: each is a link that adds a common value, or takes it off
   * while `current`. They are squarer than `FilterButton`s, which open panels, and separate,
   * unlike a `SegmentedControl`, whose choices replace each other.
   */
  type Props = { label: string; items: { label: string; href: string; current: boolean }[] };
  let { label, items }: Props = $props();
</script>

<nav aria-label={label} class="min-w-0">
  <ul class="flex flex-wrap gap-2">
    {#each items as item (item.label)}
      {@const Mark = item.current ? Check : Plus}
      <li>
        <a
          href={item.href}
          aria-current={item.current ? "true" : undefined}
          class={cn(
            "relative flex min-h-control-sm items-center gap-1.5 rounded-sm border px-2.5 text-sm font-medium no-underline focus-visible:outline-3 focus-visible:outline-focus pointer-coarse:hit-area",
            item.current
              ? "border-accent forced-highlight bg-accent-soft text-fg"
              : "border-line text-fg-muted hover:border-line-strong hover:text-fg",
          )}><Mark class="size-4 shrink-0" aria-hidden="true" />{item.label}</a
        >
      </li>
    {/each}
  </ul>
</nav>
