<script lang="ts">
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Blocks from "@lucide/svelte/icons/blocks";
  import Table from "@lucide/svelte/icons/table";
  import type { ComponentProps, Snippet } from "svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildCard from "./BuildCard.svelte";
  import BuildTable from "./BuildTable.svelte";
  import { creatorRoute, type CreatorView } from "./creator-route";
  import { categoryLabel } from "./presentation";

  /**
   * One page of a creator's or a name's builds, as cards or a table. `filters` sits above the
   * list even when it is empty, so a filter that matches nothing can be changed back; `lead`
   * sits above a non-empty list, such as a chart.
   */
  type Props = {
    url: URL;
    name: string;
    builds: { items: PublicBuildSummary[] };
    view: CreatorView;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    filters?: Snippet;
    lead?: Snippet;
  };
  let { url, name, builds, view, pagination, filters, lead }: Props = $props();

  const nav = $derived(creatorRoute.at(url));
  const pageLabels = {
    nav: m.navPagination(),
    previous: m.commonPrevious(),
    next: m.commonNext(),
  };
</script>

<Section id="builds" title={m.navBuilds()}>
  {#snippet actions()}
    {#if builds.items.length > 0}
      <SegmentedControl
        label={m.creatorView()}
        items={[
          {
            label: m.creatorViewCards(),
            icon: LayoutGrid,
            href: nav.update({ view: null }),
            current: view === "cards",
          },
          {
            label: m.creatorViewTable(),
            icon: Table,
            href: nav.update({ view: "table" }),
            current: view === "table",
          },
        ]}
      />
    {/if}
  {/snippet}
  <Layout pattern="stack" gap="md">
    {@render filters?.()}
    {#if builds.items.length === 0}
      <EmptyState icon={Blocks} title={m.creatorAccountBuildsEmpty()} />
    {:else}
      {@render lead?.()}
      {#if view === "table"}
        <BuildTable builds={builds.items} caption={m.creatorBuildsTable({ name })} captionHidden />
      {:else}
        <Layout as="ul" pattern="grid">
          {#each builds.items as build (build.id)}
            <BuildCard {build} category={categoryLabel(build.category)} as="li" />
          {/each}
        </Layout>
      {/if}
      <Pagination {...pagination} labels={pageLabels} />
    {/if}
  </Layout>
</Section>
