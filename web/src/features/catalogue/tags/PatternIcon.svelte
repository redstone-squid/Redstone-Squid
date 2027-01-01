<script lang="ts">
  import { patternDrawing, type PatternMark } from "./pattern-drawings";

  /**
   * A pattern at the size of a line of text, for beside its name. A pattern without a drawing gets
   * an empty dashed square, so names in a list still line up.
   */
  type Props = { slug: string };
  let { slug }: Props = $props();
  const drawing = $derived(patternDrawing(slug));
</script>

{#snippet mark(kind: PatternMark)}
  {#if kind === "hidden"}
    <path
      d="M1.1 6q4.9-6 9.8 0q-4.9 6-9.8 0zM2.5 10.1 9.5 1.9"
      fill="none"
      stroke="currentColor"
      stroke-width="1.15"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <circle cx="6" cy="6" r="1.3" fill="currentColor" />
  {:else if kind === "dual"}
    <path d="M5.3 2.1v7.8L.9 6zM6.7 2.1v7.8L11.1 6z" fill="currentColor" />
  {:else}
    <circle cx="6" cy="6" r="2.3" fill="#f5a623" />
    <path
      d="M9.3 6h1.4M8.3 8.3l1 1M6 9.3v1.4M3.7 8.3l-1 1M2.7 6H1.3M3.7 3.7l-1-1M6 2.7V1.3M8.3 3.7l1-1"
      stroke="#f5a623"
      stroke-width="1.1"
      stroke-linecap="round"
    />
  {/if}
{/snippet}

{#if drawing === undefined}
  <span class="size-5.5 shrink-0 border border-dashed border-line-strong" aria-hidden="true"></span>
{:else}
  <span class="relative size-5.5 shrink-0" aria-hidden="true">
    <svg
      viewBox={`0 0 ${drawing.size} ${drawing.size}`}
      shape-rendering="crispEdges"
      class={[
        "block size-full border border-line-strong",
        // Clears a gap around the mark, whatever the icon sits on.
        drawing.mark !== undefined && "mask-notch",
      ]}
    >
      {#each drawing.paths as [color, d] (color)}<path {d} fill={color} />{/each}
    </svg>
    {#if drawing.mark !== undefined}
      <svg viewBox="0 0 12 12" class="absolute -top-1 -right-1 size-3">
        {@render mark(drawing.mark)}
      </svg>
    {/if}
  </span>
{/if}
