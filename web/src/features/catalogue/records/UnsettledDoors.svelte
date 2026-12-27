<script lang="ts">
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildMention from "@/features/catalogue/builds/BuildMention.svelte";

  /** Doors that might win more sizes, but whose sources leave their sizes unclear. */
  let { builds }: { builds: PublicBuildSummary[] } = $props();
</script>

{#if builds.length > 0}
  <Layout pattern="stack" gap="xs">
    <Text size="sm" tone="muted">{m.recordsRegionUnsettled({ count: builds.length })}</Text>
    {#each builds as build (build.id)}
      <BuildMention {build} />
    {/each}
  </Layout>
{/if}
