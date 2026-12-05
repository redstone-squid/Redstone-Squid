<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { buildLabelParts } from "./presentation";

  let {
    build,
    formal = false,
  }: { build: Parameters<typeof buildLabelParts>[0]; formal?: boolean } = $props();
  const label = $derived(buildLabelParts(build, formal));
</script>

{label.title}{#if label.needsVerification}&nbsp;<span
    role="img"
    aria-label={m.buildImportNeedsVerification()}
    title={m.buildImportNeedsVerification()}>🤖</span
  >{/if}{#if label.author}{` · ${label.author}`}{/if}
