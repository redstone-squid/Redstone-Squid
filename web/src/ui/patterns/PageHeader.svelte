<script lang="ts">
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";
  import Heading from "@/ui/content/Heading.svelte";
  import Breadcrumbs from "@/ui/navigation/Breadcrumbs.svelte";
  import type { RelatedLink } from "./related-links";
  import RelatedLinks from "./RelatedLinks.svelte";

  /**
   * The top of a page: breadcrumbs, the page's only `h1`, and optional `media` (an avatar),
   * a `byline` naming who made the subject, `meta` (badges, dates), `actions`, a `notice` such
   * as a status banner, and `related`, the subject's own related records as `RelatedLinks`
   * along the header's foot. `pinActions` keeps the actions beside the title on narrow screens
   * too, for icon buttons small enough to fit there. `position` sits at the
   * end of the breadcrumbs' row, so it needs `breadcrumbs`. Scripts that replace the page
   * content move focus to the heading.
   */
  type Props = {
    title: string | Snippet;
    eyebrow?: string;
    description?: string;
    breadcrumbs?: { label: string; items: { label: string; href?: string }[] };
    position?: Snippet;
    size?: "display" | "xl";
    media?: Snippet;
    byline?: Snippet;
    meta?: Snippet;
    actions?: Snippet;
    notice?: Snippet;
    /** `label` names the navigation landmark. */
    related?: { label: string; items: RelatedLink[] };
    pinActions?: boolean;
  };
  let {
    title,
    eyebrow,
    description,
    breadcrumbs,
    position,
    size = "xl",
    media,
    byline,
    meta,
    actions,
    notice,
    related,
    pinActions = false,
  }: Props = $props();
  // Pinned, the grid has two columns at every width and the text below the title spans both
  // until the header is wide enough to leave the actions' column empty.
  const below = $derived(
    pinActions ? "col-span-full @xl:col-span-1 @xl:col-start-1" : "@xl:col-start-1",
  );
</script>

<!--
  Everything after the media shares one column, so meta lines up with the title rather than the
  avatar. Actions come last, which is where a narrow header shows them unless pinned; a wide one
  places them beside the title's last line. Related links span the whole header, clear of a narrow column.
-->
<header class="@container grid min-w-0 gap-4">
  {#if breadcrumbs}
    <div class="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1">
      <!-- A size container has no width of its own, so it needs one to share the row. -->
      <Breadcrumbs class="grow basis-64" label={breadcrumbs.label} items={breadcrumbs.items} />
      <!-- At the end even when a narrow header gives it a line of its own. -->
      {#if position}<div class="ms-auto">{@render position()}</div>{/if}
    </div>
  {/if}
  {#if notice}{@render notice()}{/if}
  <div class="flex min-w-0 items-start gap-4">
    {#if media}<div data-morph-media class="shrink-0">{@render media()}</div>{/if}
    <div
      class={cn(
        "grid min-w-0 flex-1 gap-2",
        pinActions
          ? "grid-cols-[minmax(0,1fr)_auto] gap-x-4"
          : "grid-cols-1 @xl:grid-cols-[minmax(0,1fr)_auto] @xl:gap-x-4",
      )}
    >
      <div class="min-w-0" data-morph-title>
        <Heading level={1} {size} {eyebrow} focusTarget
          >{#if typeof title === "string"}{title}{:else}{@render title()}{/if}</Heading
        >
      </div>
      {#if description}<p class={cn("max-w-prose wrap-break-word text-fg-muted", below)}>
          {description}
        </p>{/if}
      {#if byline}<div class={cn("min-w-0", below)}>{@render byline()}</div>{/if}
      {#if meta}<div class={cn("flex flex-wrap items-center gap-2", below)}>
          {@render meta()}
        </div>{/if}
      {#if actions}<div
          class={cn(
            "flex flex-wrap items-center gap-3",
            pinActions
              ? "col-start-2 row-start-1 self-start @xl:self-end"
              : "pt-2 @xl:col-start-2 @xl:row-start-1 @xl:self-end @xl:pt-0",
          )}
        >
          {@render actions()}
        </div>{/if}
    </div>
  </div>
  {#if related}<RelatedLinks label={related.label} items={related.items} />{/if}
</header>
