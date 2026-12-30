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
   * `run` marks the card's place in a run of cards that belong together in a `Layout` grid,
   * such as one record's holders. The run's cards share one outline that spans the grid gap and
   * stays open where the run wraps to the next row; `first` and `last` close its ends.
   * `runLabel` names the run in a tag on the first card's edge of the outline. The tag rises
   * into the gap above, so give the grid a row gap of at least `gap-y-6`.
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
    run?: "first" | "middle" | "last";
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
  <svelte:element this={as} data-card-run={run} class="relative min-w-0">
    {@render card("div", "h-full")}
    {#if run === "first" && runLabel !== undefined}
      <span
        data-card-run-label
        class="pointer-events-none absolute z-sticky rounded-full border border-line-strong bg-surface px-2 py-0.5 text-xs leading-none text-fg-muted"
        >{runLabel}</span
      >
    {/if}
  </svelte:element>
{/if}

{#snippet card(element: "article" | "li" | "div", fill?: string)}
  <svelte:element
    this={element}
    data-morph-item
    class={cn(
      "@container relative isolate flex min-w-0 flex-col overflow-hidden rounded-md border shadow-card print:break-inside-avoid",
      href !== undefined &&
        "transition-[border-color] duration-fast hover:border-line-strong has-[[data-card-link]:focus-visible]:outline-3 has-[[data-card-link]:focus-visible]:outline-offset-3 has-[[data-card-link]:focus-visible]:outline-focus",
      tones[tone],
      fill,
      className,
    )}
  >
    {#if media}<div data-morph-media class="border-b border-line">{@render media()}</div>{/if}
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

  /* The label sits on the outline's top edge, clear of the rounded corner. */
  [data-card-run-label] {
    inset-block-start: calc(var(--spacing) * -1);
    inset-inline-start: calc(var(--radius-md) + var(--spacing) * 2);
    translate: 0 -50%;
  }

  /* The title link stretches over the card; other controls stay clickable on top. */
  :is([data-card-body], [data-card-footer])
    :global(:is(a, button, input, select, textarea, summary):not([data-card-link])) {
    position: relative;
    z-index: var(--z-sticky);
  }
</style>
