<script lang="ts">
  import Library from "@lucide/svelte/icons/library";
  import Plus from "@lucide/svelte/icons/plus";
  import type { ComponentProps } from "svelte";
  import type { CollectionSummary, PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { collectionRoute, favouritesRoute, newCollectionRoute } from "@/navigation/accounts";
  import Button from "@/ui/actions/Button.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import CollectionCard from "./CollectionCard.svelte";
  import { collectionVisibilityLabel } from "./presentation";

  /**
   * The visitor's collections, most recently updated first, after a card for their favourites,
   * which stays when they have no collections yet.
   */
  type Props = {
    collections: { items: CollectionSummary[] };
    favourites: { items: PublicBuildSummary[]; total: number };
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    failure: string | null;
  };
  let { collections, favourites, pagination, failure }: Props = $props();
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader title={m.collectionsTitle()}>
    {#snippet actions()}
      <Button href={newCollectionRoute.href()} variant="primary" icon={Plus} data-form-dialog
        >{m.collectionsNew()}</Button
      >
    {/snippet}
  </PageHeader>
  {#if failure}<Notice tone="danger" role="alert">{failure}</Notice>{/if}
  <Layout as="ul" pattern="grid">
    <CollectionCard
      title={m.favouritesTitle()}
      href={favouritesRoute.href()}
      previews={favourites.items.flatMap((build) => (build.preview ? [build.preview] : []))}
      facts={[m.favouritesCount({ count: favourites.total })]}
    />
    {#each collections.items as collection (collection.id)}
      <CollectionCard
        title={collection.title}
        href={collectionRoute({ id: collection.id }).href()}
        previews={collection.thumbnails}
        facts={[
          `${m.collectionEntryCount({ count: collection.entry_count })} · ${collectionVisibilityLabel(collection.visibility)}`,
          m.collectionUpdated({ date: collection.updated_at }),
        ]}
      />
    {/each}
  </Layout>
  {#if collections.items.length === 0}
    <EmptyState
      icon={Library}
      title={m.collectionsEmpty()}
      description={m.collectionsEmptyDetail()}
    />
  {/if}
  <Pagination
    {...pagination}
    labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
  />
</Layout>
