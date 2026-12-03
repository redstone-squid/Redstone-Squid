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
  <svelte:element this={as} data-card-run={run} class="relative min-w-0 p-1.5">
    {@render card("div", "h-full")}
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
  /* A run's outline reaches halfway across the grid gap on each side, joining its neighbours'. */
  [data-card-run]::before {
    content: "";
    position: absolute;
    inset-block: 0;
    inset-inline: calc(var(--spacing) * -2);
    border-block: 1px solid var(--color-line-strong);
    pointer-events: none;
  }
  [data-card-run="first"]::before {
    inset-inline-start: 0;
    border-inline-start: 1px solid var(--color-line-strong);
    border-start-start-radius: var(--radius-md);
    border-end-start-radius: var(--radius-md);
  }
  [data-card-run="last"]::before {
    inset-inline-end: 0;
    border-inline-end: 1px solid var(--color-line-strong);
    border-start-end-radius: var(--radius-md);
    border-end-end-radius: var(--radius-md);
  }

  /* The title link stretches over the card; other controls stay clickable on top. */
  :is([data-card-body], [data-card-footer])
    :global(:is(a, button, input, select, textarea, summary):not([data-card-link])) {
    position: relative;
    z-index: var(--z-sticky);
  }
</style>
