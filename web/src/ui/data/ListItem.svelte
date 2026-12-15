<script lang="ts">
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";

  /**
   * One row of a `List`: an optional `leading` icon, avatar, or thumbnail; a title, linked to
   * `href` across the whole row; `meta` such as badges and times; and `trailing` actions.
   * Links and controls anywhere in the row stay clickable above the row link. `unread` adds a
   * marker, on the corner of `leading` when there is one so rows stay aligned, and announces
   * `unreadLabel` before the title.
   */
  type Props = {
    /** Lets links and redirects point at this row. */
    id?: string;
    title: string | Snippet;
    href?: string;
    /** A hover card previewing the destination, from `hoverCard()` in `overlays/hover-card`. */
    hoverCard?: string;
    description?: string;
    unread?: boolean;
    unreadLabel?: string;
    density?: "comfortable" | "compact";
    leading?: Snippet;
    meta?: Snippet;
    trailing?: Snippet;
    children?: Snippet;
  };
  let {
    id,
    title,
    href,
    hoverCard,
    description,
    unread = false,
    unreadLabel,
    density = "comfortable",
    leading,
    meta,
    trailing,
    children,
  }: Props = $props();
</script>

<li
  {id}
  class={cn(
    "relative isolate flex min-w-0 items-start gap-3",
    density === "compact" ? "px-3 py-2" : "px-4 py-3",
    href !== undefined &&
      "hover:bg-surface-muted has-[[data-row-link]:focus-visible]:outline-3 has-[[data-row-link]:focus-visible]:-outline-offset-3 has-[[data-row-link]:focus-visible]:outline-focus",
    unread && "bg-accent-soft/40",
  )}
>
  {#if leading}<div class="relative shrink-0">
      {@render leading()}{#if unread}<span
          class="absolute -end-0.5 -top-0.5 size-2.5 rounded-full forced-highlight bg-accent ring-2 ring-surface"
          aria-hidden="true"
        ></span>{/if}
    </div>{:else if unread}<span
      class="mt-2 size-2 shrink-0 rounded-full forced-highlight bg-accent"
      aria-hidden="true"
    ></span>{/if}
  <div data-row-body class="grid min-w-0 flex-1 gap-1">
    <p class={cn("min-w-0 wrap-break-word", unread ? "font-semibold" : "font-medium")}>
      {#if unread && unreadLabel !== undefined}<span class="sr-only">{unreadLabel}:</span>{/if}
      {#if href !== undefined}<a
          {href}
          data-row-link
          data-hover-card={hoverCard}
          class="no-underline after:absolute after:inset-0 hover:underline focus-visible:outline-none"
          >{#if typeof title === "string"}{title}{:else}{@render title()}{/if}</a
        >{:else}{#if typeof title === "string"}{title}{:else}{@render title()}{/if}{/if}
    </p>
    {#if description}<p class="text-sm wrap-break-word text-fg-muted">{description}</p>{/if}
    {#if meta}<div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
        {@render meta()}
      </div>{/if}
    {@render children?.()}
  </div>
  {#if trailing}<div class="relative z-sticky flex shrink-0 items-center gap-2">
      {@render trailing()}
    </div>{/if}
</li>

<style>
  /* The title link stretches over the row; other controls in the body stay clickable on top. */
  [data-row-body] :global(:is(a, button, input, select, textarea, summary):not([data-row-link])) {
    position: relative;
    z-index: var(--z-sticky);
  }
</style>
