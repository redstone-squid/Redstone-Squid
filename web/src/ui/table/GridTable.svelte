<script lang="ts">
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";

  /**
   * A value for every pair of two whole numbers from 1 to `side`, such as by width and height.
   * `across` and `down` name the axes. Every cell with an `href` is one link, the `current` one
   * is dark and an `empty` one recedes. A cell is small on a phone: `cell` can show more from a
   * `@4xl` container up.
   */
  type Cell = {
    href?: string;
    current?: boolean;
    empty?: boolean;
    title?: string;
    /** A hover card previewing the destination, from `hoverCard()` in `overlays/hover-card`. */
    hoverCard?: string;
  };
  type Props = {
    caption: string;
    side: number;
    across: string;
    down: string;
    describe: (column: number, row: number) => Cell;
    cell: Snippet<[column: number, row: number]>;
  };
  let { caption, side, across, down, describe, cell }: Props = $props();
  const steps = $derived(Array.from({ length: side }, (_, index) => index + 1));
  const header =
    "h-8 border-e border-b border-line bg-surface-muted p-0 text-center text-xs font-semibold text-fg-muted";
  const box =
    "grid h-14 content-center justify-items-center -outline-offset-2 @4xl:h-21 @4xl:content-start @4xl:justify-items-stretch @4xl:px-2.5 @4xl:py-2";
</script>

<div class="@container">
  <table
    class="w-full table-fixed border-separate border-spacing-0 overflow-clip rounded-md border-s border-t border-line bg-surface"
  >
    <caption class="sr-only">{caption}</caption>
    <thead>
      <tr>
        <th scope="col" class={cn(header, "w-6 leading-tight @4xl:w-20")}>
          <span class="sr-only @4xl:not-sr-only">
            {across} <span aria-hidden="true">→</span><br />
            {down} <span aria-hidden="true">↓</span>
          </span>
        </th>
        {#each steps as column (column)}<th scope="col" class={header}>{column}</th>{/each}
      </tr>
    </thead>
    <tbody>
      {#each steps as row (row)}
        <tr>
          <th scope="row" class={header}>{row}</th>
          {#each steps as column (column)}
            {@const {
              href,
              current = false,
              empty = false,
              title,
              hoverCard,
            } = describe(column, row)}
            <td class={cn("border-e border-b border-line p-0", empty && "bg-canvas")}>
              {#if href === undefined || current}
                <span
                  class={cn(box, current && "bg-fg text-canvas")}
                  aria-current={current ? "true" : undefined}
                  {title}>{@render cell(column, row)}</span
                >
              {:else}
                <a
                  {href}
                  {title}
                  class={cn(box, "text-fg no-underline hover:bg-surface-muted")}
                  data-hover-card={hoverCard}>{@render cell(column, row)}</a
                >
              {/if}
            </td>
          {/each}
        </tr>
      {/each}
    </tbody>
  </table>
</div>
