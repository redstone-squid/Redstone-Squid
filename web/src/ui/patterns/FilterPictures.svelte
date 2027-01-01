<script lang="ts">
  import type { Snippet } from "svelte";

  type Picture = {
    value: string;
    label: string;
    href: string;
    current: boolean;
    /** Shown but not followed, for an option that would match nothing. */
    disabled?: boolean;
  };

  /**
   * Common values of a filter that people know by sight, for a `FilterRow`: links that each show
   * a small `picture` and a name, and add the value or take it off while `current`. They combine,
   * unlike a `SegmentedControl`'s choices. `more` ends them with a `FilterButton` drawn as a
   * `segment`, for the other values.
   */
  type Props = {
    label: string;
    items: Picture[];
    picture: Snippet<[Picture]>;
    more?: Snippet;
  };
  let { label, items, picture, more }: Props = $props();
</script>

<nav aria-label={label} class="min-w-0">
  <ul class="flex flex-wrap items-center gap-1">
    {#each items as item (item.value)}
      <li>
        <a
          href={item.disabled === true ? undefined : item.href}
          aria-disabled={item.disabled === true ? "true" : undefined}
          aria-current={item.current ? "true" : undefined}
          class={[
            "relative flex min-h-control-sm items-center gap-2 rounded-sm border ps-2 pe-2.5 text-sm font-medium text-fg no-underline focus-visible:outline-3 focus-visible:outline-focus pointer-coarse:hit-area",
            item.current
              ? "border-accent forced-highlight bg-accent-soft"
              : "border-transparent bg-surface hover:bg-selected",
            "aria-disabled:cursor-not-allowed aria-disabled:opacity-60 aria-disabled:hover:bg-surface",
          ]}>{@render picture(item)}{item.label}</a
        >
      </li>
    {/each}
    {#if more}<li class="min-w-0">{@render more()}</li>{/if}
  </ul>
</nav>
