<script lang="ts">
  import type { ComplexOpening } from "@/generated/types.gen";
  import { openingSummary } from "@/locales/openings";
  import VisuallyHidden from "@/ui/content/VisuallyHidden.svelte";

  /**
   * A build's title with a dotted underline on the word "Expandable" when it leaves out a complex
   * opening. Use it in links whose hover card shows the build, since the card lists the formulas.
   */
  type Props = { title: string; opening: ComplexOpening | null | undefined };
  let { title, opening }: Props = $props();
  const start = $derived(opening == null ? -1 : title.lastIndexOf(opening.term));
</script>

{#if opening == null || start === -1}{title}{:else}{title.slice(0, start)}<span
    class="underline decoration-dotted decoration-2 underline-offset-4">{opening.term}</span
  >{title.slice(start + opening.term.length)}<VisuallyHidden
    >, {openingSummary(opening)}</VisuallyHidden
  >{/if}
