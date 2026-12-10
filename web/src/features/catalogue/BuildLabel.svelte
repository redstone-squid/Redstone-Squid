<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { buildLabelParts } from "./presentation";

  /**
   * A build's heading. `subtitle` adds the catalogue name on its own muted line under a creator's
   * name; turn it off where a record or page header already says what the build is.
   */
  let {
    build,
    formal = false,
    subtitle = true,
  }: {
    build: Parameters<typeof buildLabelParts>[0];
    formal?: boolean;
    subtitle?: boolean;
  } = $props();
  const label = $derived(buildLabelParts(build, formal));
</script>

{label.title}{#if label.needsVerification}&nbsp;<span
    role="img"
    aria-label={m.buildImportNeedsVerification()}
    title={m.buildImportNeedsVerification()}>🤖</span
  >{/if}{#if subtitle && label.subtitle}<span class="block text-sm font-normal text-fg-muted"
    >{label.subtitle}</span
  >{/if}
