<script lang="ts">
  import type { Snippet } from "svelte";
  import * as m from "@/locales/messages.gen";
  import OpeningHint from "./OpeningHint.svelte";
  import { buildLabelParts } from "./presentation";

  /**
   * A build's heading. `subtitle` adds the catalogue name on its own muted line under a creator's
   * name; turn it off where a record or page header already says what the build is. `hint` marks
   * a title that leaves out a complex opening; see `OpeningHint`.
   */
  let {
    build,
    formal = false,
    subtitle = true,
    hint = false,
    highlight,
  }: {
    build: Parameters<typeof buildLabelParts>[0];
    formal?: boolean;
    subtitle?: boolean;
    hint?: boolean;
    highlight?: Snippet<[string, string]>;
  } = $props();
  const label = $derived(buildLabelParts(build, formal));
</script>

{#if highlight}{@render highlight(
    label.title,
    build.given_name == null ? "title" : "name",
  )}{:else if hint && build.given_name == null}<OpeningHint
    title={label.title}
    opening={build.catalogue_name.opening}
  />{:else}{label.title}{/if}{#if label.needsVerification}&nbsp;<span
    role="img"
    aria-label={m.buildImportNeedsVerification()}
    title={m.buildImportNeedsVerification()}>🤖</span
  >{/if}{#if subtitle && label.subtitle}<span
    class="block text-sm font-normal text-pretty text-fg-muted"
    >{#if highlight}{@render highlight(label.subtitle, "title")}{:else}{label.subtitle}{/if}</span
  >{/if}
