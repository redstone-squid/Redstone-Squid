<script lang="ts">
  import InfoTip from "@/ui/overlays/InfoTip.svelte";
  import type { FieldHelp } from "./field";

  /** The (i) after a field's label that opens its `help`. Renders nothing without one. */
  let { help }: { help: FieldHelp | undefined } = $props();
</script>

{#if help}<InfoTip label={help.label}>{help.text}</InfoTip>{/if}
