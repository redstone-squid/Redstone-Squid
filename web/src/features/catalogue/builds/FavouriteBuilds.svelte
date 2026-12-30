<script lang="ts">
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Star from "@lucide/svelte/icons/star";
  import Table from "@lucide/svelte/icons/table";
  import type { ComponentProps } from "svelte";
  import type { BuildDetail, PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import VisuallyHidden from "@/ui/content/VisuallyHidden.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import { buildsRoute } from "./builds-route";
  import BuildCard from "./BuildCard.svelte";
  import BuildTable from "./BuildTable.svelte";
  import type { BuildView } from "./builds-route";
  import { buildName } from "./presentation";

  /**
   * The visitor's favourite builds, newest first, as cards or a table. Each card can be
   * removed with a POST form; `undo` is the build just removed, offered back in a notice.
   */
  type Props = {
    builds: { items: PublicBuildSummary[]; total: number };
    view: BuildView;
    viewLinks: Record<BuildView, string>;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    undo: BuildDetail | null;
  };
  let { builds, view, viewLinks, pagination, undo }: Props = $props();
  const title = m.favouritesTitle();
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader {title} description={m.favouritesCount({ count: builds.total })}>
    {#snippet actions()}
      {#if builds.items.length > 0}
        <SegmentedControl
          iconOnly
          label={m.creatorView()}
          items={[
            {
              label: m.creatorViewCards(),
              icon: LayoutGrid,
              href: viewLinks.cards,
              current: view === "cards",
            },
            {
              label: m.creatorViewTable(),
              icon: Table,
              href: viewLinks.table,
              current: view === "table",
            },
          ]}
        />
      {/if}
    {/snippet}
  </PageHeader>
  {#if undo}
    <Notice outcome role="status">
      {m.favouritesRemoved({ title: buildName(undo) })}
      {#snippet actions()}
        <form method="post">
          <input type="hidden" name="build_id" value={undo.id} />
          <Button type="submit" name="favourite" value="add" size="sm">{m.commonUndo()}</Button>
        </form>
      {/snippet}
    </Notice>
  {/if}
  {#if builds.items.length === 0}
    <EmptyState icon={Star} size="page" title={m.favouritesEmpty()}>
      {#snippet actions()}
        <Button href={buildsRoute.href()}>{m.favouritesBrowse()}</Button>
      {/snippet}
    </EmptyState>
  {:else}
    <Layout pattern="stack" gap="xl" data-list>
      {#if view === "table"}
        <BuildTable builds={builds.items} caption={title} captionHidden />
      {:else}
        <Layout as="ul" pattern="grid">
          {#each builds.items as build (build.id)}
            <Layout as="li" pattern="stack" gap="xs">
              <BuildCard {build} headingLevel={2} />
              <form method="post">
                <input type="hidden" name="build_id" value={build.id} />
                <Button type="submit" name="favourite" value="remove" variant="quiet" size="sm">
                  {m.favouritesRemove()}<VisuallyHidden>: {buildName(build)}</VisuallyHidden>
                </Button>
              </form>
            </Layout>
          {/each}
        </Layout>
      {/if}
      <Pagination
        {...pagination}
        labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
      />
    </Layout>
  {/if}
</Layout>
