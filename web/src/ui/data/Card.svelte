<script lang="ts">
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";
  import Heading from "@/ui/content/Heading.svelte";

  /**
   * A bordered surface for one item. With `title` and `href`, the title link covers the whole
   * card, so the card is clickable while screen readers hear only the title; links and buttons
   * in the body and footer stay clickable on top of it. Without `href` it is a plain surface.
   *
   * `headingLevel` follows the heading the card sits under: 2 directly under the page title.
   *
   * `run` places the card in a run of `length` cards that belong together in a `Layout` grid,
   * such as one series' records. The run's cards share one outline that spans the grid gap and
   * stays open where the run wraps to the next row. `runLabel` names the run in a tag on the
   * outline's top edge, above its first card and, in a `tile-pair` grid, above the first card of
   * every row it wraps onto; there the tag may stretch over the run's cards in that row. The tag
   * rises into the gap above, so give the grid a row gap of at least `gap-y-6`.
   */
  type Props = {
    as?: "article" | "li" | "div";
    title?: string | Snippet;
    href?: string;
    headingLevel?: 2 | 3 | 4;
    eyebrow?: string;
    padding?: "sm" | "md" | "lg";
    tone?: "default" | "muted" | "selected" | "warning";
    media?: Snippet;
    footer?: Snippet;
    run?: { index: number; length: number };
    runLabel?: string;
    class?: string;
    children?: Snippet;
  };
  let {
    as = "article",
    title,
    href,
    headingLevel = 3,
    eyebrow,
    padding = "md",
    tone = "default",
    media,
    footer,
    run,
    runLabel,
    class: className,
    children,
  }: Props = $props();
  const paddings = { sm: "p-3", md: "p-4 @sm:p-5", lg: "p-5 @sm:p-6" };
  const tones = {
    default: "border-line bg-surface",
    muted: "border-line bg-surface-muted",
    selected: "border-accent bg-accent-soft",
    warning: "border-warning bg-warning-soft",
  };
</script>

{#if run === undefined}
  {@render card(as)}
{:else}
  {@const position = run.index === 0 ? "first" : run.index === run.length - 1 ? "last" : "middle"}
  <svelte:element
    this={as}
    data-card-run={position}
    data-card-run-rest={Math.min(run.length - run.index, 8)}
    class="relative min-w-0"
  >
    {@render card("div", "h-full")}
    {#if runLabel !== undefined}
      <!-- Later cards repeat the label where they start a row; the first one names the run. -->
      <span
        data-card-run-label={position === "first" ? "" : "repeat"}
        aria-hidden={position === "first" ? undefined : "true"}
        class="pointer-events-none absolute z-sticky truncate rounded-full border border-line-strong bg-surface px-2 py-0.5 text-xs leading-none text-fg-muted"
        >{runLabel}</span
      >
    {/if}
  </svelte:element>
{/if}

{#snippet card(element: "article" | "li" | "div", fill?: string)}
  <svelte:element
    this={element}
    class={cn(
      "@container relative isolate flex min-w-0 flex-col overflow-hidden rounded-md border shadow-card print:break-inside-avoid",
      href !== undefined &&
        "transition-[border-color] duration-fast hover:border-line-strong has-[[data-card-link]:focus-visible]:outline-3 has-[[data-card-link]:focus-visible]:outline-offset-3 has-[[data-card-link]:focus-visible]:outline-focus",
      tones[tone],
      fill,
      className,
    )}
  >
    {#if media}<div class="border-b border-line">{@render media()}</div>{/if}
    <div
      data-card-body
      class={cn("grid min-w-0 flex-1 content-start gap-2 wrap-break-word", paddings[padding])}
    >
      {#if title !== undefined}
        <Heading level={headingLevel} size="md" {eyebrow}>
          {#if href !== undefined}<a
              {href}
              data-card-link
              class="no-underline after:absolute after:inset-0 hover:underline focus-visible:outline-none"
              >{#if typeof title === "string"}{title}{:else}{@render title()}{/if}</a
            >{:else}{#if typeof title === "string"}{title}{:else}{@render title()}{/if}{/if}
        </Heading>
      {/if}
      {@render children?.()}
    </div>
    {#if footer}<div data-card-footer class={cn("border-t border-line", paddings[padding])}>
        {@render footer()}
      </div>{/if}
  </svelte:element>
{/snippet}

<style>
  /*
   * A run's outline sits just outside its cards, so they keep the size of the cards beside
   * them, and reaches halfway across the grid gap to join its neighbours'. Its corners follow
   * the cards' at that distance. It is filled, so the ring and the gaps read as one tray behind
   * the cards.
   */
  [data-card-run]::before {
    --run-offset: var(--spacing);
    --run-radius: calc(var(--radius-md) + var(--run-offset));
    content: "";
    position: absolute;
    inset-block: calc(var(--run-offset) * -1);
    inset-inline: calc(var(--spacing) * -2);
    border-block: 1px solid var(--color-line-strong);
    background: var(--color-surface-muted);
    pointer-events: none;
  }
  [data-card-run="first"]::before {
    inset-inline-start: calc(var(--run-offset) * -1);
    border-inline-start: 1px solid var(--color-line-strong);
    border-start-start-radius: var(--run-radius);
    border-end-start-radius: var(--run-radius);
  }
  [data-card-run="last"]::before {
    inset-inline-end: calc(var(--run-offset) * -1);
    border-inline-end: 1px solid var(--color-line-strong);
    border-start-end-radius: var(--run-radius);
    border-end-end-radius: var(--run-radius);
  }

  /*
   * The label sits on the outline's top edge, clear of the rounded corner. Where the grid says
   * which column the card is in, it may reach over the run's later cards in the same row;
   * elsewhere it stays over its own card. It is cut short rather than spill past either.
   */
  [data-card-run] {
    --run-rest: 8;
    --run-span: min(var(--run-rest), var(--grid-cols) - var(--grid-col) + 1);
    --run-room: calc(
      var(--run-span) * (100cqi + var(--grid-gap)) / var(--grid-cols) - var(--grid-gap)
    );
  }
  [data-card-run-rest="1"] {
    --run-rest: 1;
  }
  [data-card-run-rest="2"] {
    --run-rest: 2;
  }
  [data-card-run-rest="3"] {
    --run-rest: 3;
  }
  [data-card-run-rest="4"] {
    --run-rest: 4;
  }
  [data-card-run-rest="5"] {
    --run-rest: 5;
  }
  [data-card-run-rest="6"] {
    --run-rest: 6;
  }
  [data-card-run-rest="7"] {
    --run-rest: 7;
  }
  [data-card-run-label] {
    inset-block-start: calc(var(--spacing) * -1);
    inset-inline-start: calc(var(--radius-md) + var(--spacing) * 2);
    max-inline-size: calc(var(--run-room, 100%) - var(--radius-md) - var(--spacing) * 4);
    translate: 0 -50%;
  }
  [data-card-run-label="repeat"] {
    display: var(--grid-row-start, none);
  }

  /* The title link stretches over the card; other controls stay clickable on top. */
  :is([data-card-body], [data-card-footer])
    :global(:is(a, button, input, select, textarea, summary):not([data-card-link])) {
    position: relative;
    z-index: var(--z-sticky);
  }
</style>
