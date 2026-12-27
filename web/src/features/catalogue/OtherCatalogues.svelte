<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /** Other sites' catalogues, for the redstone this one doesn't focus on. */
  const catalogues = [
    { label: m.otherCataloguesComputers, href: "https://redstonedb.com/" },
    { label: m.otherCataloguesFlyingMachines, href: "https://flying-machine-db.vercel.app/" },
  ];
</script>

<Section title={m.otherCataloguesTitle()}>
  <Layout as="ul" pattern="cluster">
    {#each catalogues as { label, href } (href)}
      <li><Link {href} externalLabel={m.catalogueExternal()}>{label()}</Link></li>
    {/each}
  </Layout>
</Section>
