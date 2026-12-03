<script lang="ts">
  import { getContext, type Snippet } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";
  import Badge from "@/ui/feedback/Badge.svelte";
  import { LIVE_FILTERS, type LiveFilters } from "./live-filters";

  /**
   * Filter fields in a GET form, so every filtered listing has a URL and works without
   * JavaScript. `hidden` keeps parameters the fields don't own, such as the query and view.
   * `activeLabel` ("2 active") is shown beside the title; `resetHref` is the unfiltered URL.
   *
   * Inside a hydrated `FilterBar`, changes apply as they happen, so the Apply button hides.
   */
  type Props = {
    action: string;
    title: string;
    activeLabel?: string;
    applyLabel: string;
    resetHref?: string;
    resetLabel?: string;
    hidden?: [string, string][];
    class?: string;
    children: Snippet;
  };
  let {
    action,
    title,
    activeLabel,
    applyLabel,
    resetHref,
    resetLabel,
    hidden = [],
    class: className,
    children,
  }: Props = $props();
  const id = $props.id();
  const live = getContext<LiveFilters | undefined>(LIVE_FILTERS);
  const applies = $derived(live?.hydrated !== true);
</script>

<form
  method="get"
  {action}
  aria-labelledby={`${id}-title`}
  class={cn("grid min-w-0 content-start gap-5", className)}
>
  <div class="flex min-w-0 flex-wrap items-center gap-2">
    <h2 id={`${id}-title`} class="text-lg font-bold">{title}</h2>
    {#if activeLabel !== undefined}<Badge>{activeLabel}</Badge>{/if}
  </div>
  {#each hidden as [key, value], index (index)}
    <input type="hidden" name={key} {value} />
  {/each}
  <div class="grid min-w-0 gap-4">{@render children()}</div>
  {#if applies || resetHref !== undefined}
    <div class="flex flex-wrap items-center gap-3">
      {#if applies}<Button type="submit" variant="primary">{applyLabel}</Button>{/if}
      {#if resetHref !== undefined}<Button href={resetHref} variant="quiet">{resetLabel}</Button
        >{/if}
    </div>
  {/if}
</form>
