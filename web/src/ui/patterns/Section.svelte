<script lang="ts">
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";
  import Heading from "@/ui/content/Heading.svelte";

  /**
   * A titled part of a page, labelled by its heading. `surface` draws it as a panel; `actions`
   * sit beside the title, such as "View all".
   */
  type Props = {
    title: string;
    level?: 2 | 3;
    description?: string;
    surface?: boolean;
    id?: string;
    actions?: Snippet;
    class?: string;
    children: Snippet;
  };
  let {
    title,
    level = 2,
    description,
    surface = false,
    id,
    actions,
    class: className,
    children,
  }: Props = $props();
  const generated = $props.id();
  const headingId = $derived(id ?? `${generated}-heading`);
</script>

<section
  aria-labelledby={headingId}
  class={cn(
    "grid min-w-0 content-start gap-4",
    surface && "rounded-md border border-line bg-surface p-panel shadow-card",
    className,
  )}
>
  <!-- One shrinkable column, so a long title or description wraps instead of widening the section. -->
  <div class="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-1">
    <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <Heading {level} id={headingId} class="min-w-0">{title}</Heading>
      {#if actions}<div class="flex flex-wrap items-center gap-3">{@render actions()}</div>{/if}
    </div>
    {#if description}<p class="max-w-prose text-sm wrap-break-word text-fg-muted">
        {description}
      </p>{/if}
  </div>
  {@render children()}
</section>
