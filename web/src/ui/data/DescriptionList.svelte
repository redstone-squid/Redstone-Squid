<script lang="ts">
  import { cn } from "@/ui/cn";
  import Link from "@/ui/content/Link.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import type { TimeText } from "@/ui/content/types";

  /** `hoverCard` and `externalLabel` work as on `Link`. */
  type Parts = { text: string; href?: string; hoverCard?: string; externalLabel?: string }[];
  type Item = { term: string; value: string | TimeText | Parts; numeric?: boolean; href?: string };

  /**
   * Labelled values, such as a build's specifications. `stacked` puts each term above its
   * value, `inline` puts pairs side by side in a wrapping row, and `grid` does the same with
   * each pair at least a column wide, so short values line up and long ones keep their width. `numeric` uses tabular figures for measurements. A `TimeText` value renders as a `Timestamp`.
   */
  type Props = {
    items: Item[];
    layout?: "stacked" | "inline" | "grid";
    size?: "sm" | "md";
    divided?: boolean;
    class?: string;
  };
  let {
    items,
    layout = "stacked",
    size = "md",
    divided = false,
    class: className,
  }: Props = $props();
  const layouts = {
    stacked: "grid gap-3",
    inline: "flex flex-wrap gap-x-6 gap-y-3",
    grid: "flex flex-wrap gap-x-8 gap-y-4",
  };
</script>

{#snippet value(value: string | TimeText)}
  {#if typeof value === "string"}{value}{:else}<Timestamp {...value} />{/if}
{/snippet}

<dl
  class={cn(
    "min-w-0",
    size === "sm" ? "text-xs" : "text-sm",
    layouts[layout],
    divided && "border-t border-line pt-3",
    className,
  )}
>
  {#each items as item (item.term)}
    <div class={layout === "grid" ? "max-w-full min-w-tile" : "min-w-0"}>
      <dt class="text-fg-muted">{item.term}</dt>
      <dd class={cn("mt-0.5 wrap-break-word text-fg", item.numeric === true && "tabular-nums")}>
        {#if Array.isArray(item.value)}
          {#each item.value as part (part)}
            {#if part.href}<Link
                variant="subtle"
                class="text-fg focus-visible:underline"
                href={part.href}
                hoverCard={part.hoverCard}
                externalLabel={part.externalLabel}>{part.text}</Link
              >{:else}{part.text}{/if}
          {/each}
        {:else if item.href !== undefined}<a href={item.href}>{@render value(item.value)}</a
          >{:else}{@render value(item.value)}{/if}
      </dd>
    </div>
  {/each}
</dl>
