<script lang="ts">
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildCard from "./BuildCard.svelte";

  /** Where to look next from a build page. */
  let { builds }: { builds: PublicBuildSummary[] } = $props();
</script>

<Section title={m.buildSimilar()}>
  <Layout as="ul" pattern="grid" min="tile">
    {#each builds as build (build.id)}
      <BuildCard {build} as="li" />
    {/each}
  </Layout>
</Section>
