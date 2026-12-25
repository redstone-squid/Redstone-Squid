<script lang="ts">
  import type { ComponentProps, Snippet } from "svelte";
  import * as m from "@/locales/messages.gen";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildBrowser from "@/features/catalogue/builds/BuildBrowser.svelte";

  /**
   * A creator's or a name's builds, browsed like the builds page, as cards or a table.
   * `owners` sits above the kind tabs, for the filters that choose whose builds these are.
   */
  type Props = Omit<ComponentProps<typeof BuildBrowser>, "headingLevel" | "empty" | "table"> & {
    name: string;
    owners?: Snippet;
  };
  let { name, owners, ...browser }: Props = $props();
</script>

<Section id="builds" title={m.navBuilds()}>
  <Layout pattern="stack" gap="md">
    {@render owners?.()}
    <BuildBrowser
      {...browser}
      headingLevel={3}
      empty={m.creatorAccountBuildsEmpty()}
      table={m.creatorBuildsTable({ name })}
    />
  </Layout>
</Section>
