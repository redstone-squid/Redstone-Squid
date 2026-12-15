<script lang="ts">
  import type { Snippet } from "svelte";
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
    highlight,
  }: {
    build: Parameters<typeof buildLabelParts>[0];
    formal?: boolean;
    subtitle?: boolean;
    highlight?: Snippet<[string, string]>;
  } = $props();
  const label = $derived(buildLabelParts(build, formal));
</script>

{#if highlight}{@render highlight(
    label.title,
    build.given_name == null ? "title" : "name",
  )}{:else}{label.title}{/if}{#if label.needsVerification}&nbsp;<span
    role="img"
    aria-label={m.buildImportNeedsVerification()}
    title={m.buildImportNeedsVerification()}>🤖</span
  >{/if}{#if subtitle && label.subtitle}<span
    class="block text-sm font-normal text-pretty text-fg-muted"
    >{#if highlight}{@render highlight(label.subtitle, "title")}{:else}{label.subtitle}{/if}</span
  >{/if}
