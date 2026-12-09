<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Library from "@lucide/svelte/icons/library";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import type { CollectionDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { collectionRoute, creatorRoute } from "@/navigation/accounts";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildsRoute } from "./builds-route";
  import CollectionEntry from "./CollectionEntry.svelte";
  import CollectionSettingsForm from "./CollectionSettingsForm.svelte";
  import { collectionVisibilityLabel } from "./presentation";

  /**
   * A collection: its entries in the owner's order, each with the owner's note. The owner's
   * `editing` view keeps that layout and adds the settings form and each entry's controls, all
   * POST forms to this page that send `etag`. `removed` is the entry the last form removed,
   * offered back; `confirmingDelete` asks the owner to confirm deleting the collection.
   */
  type Props = {
    collection: CollectionDetail;
    etag: string | null;
    owned: boolean;
    editing: boolean;
    confirmingDelete: boolean;
    failure: string | null;
    removed: {
      target: { kind: string; id: number | string };
      note: string | null;
      title: string;
      before: string | null;
    } | null;
  };
  let { collection, etag, owned, editing, confirmingDelete, failure, removed }: Props = $props();

  const route = $derived(collectionRoute({ id: collection.id }));
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader title={collection.title} description={collection.description ?? undefined}>
    {#snippet meta()}
      {#if collection.owner}
        <Link href={creatorRoute({ id: collection.owner.id }).href()}
          >{m.collectionBy({
            name: collection.owner.display_name ?? m.creatorUnnamed(),
          })}</Link
        >
      {/if}
      <Text as="span" size="sm" tone="muted"
        >{m.collectionEntryCount({ count: collection.entry_count })}</Text
      >
      <Text as="span" size="sm" tone="muted"
        >{m.collectionUpdated({ date: collection.updated_at })}</Text
      >
      {#if owned}
        <Badge>{collectionVisibilityLabel(collection.visibility)}</Badge>
      {/if}
    {/snippet}
    {#snippet actions()}
      {#if owned && editing}
        <Button href={route.href()} variant="primary" icon={Check}>{m.collectionDone()}</Button>
      {:else if owned}
        <Button href={route.href({ query: { edit: "1" } })} variant="primary" icon={Pencil}
          >{m.collectionEdit()}</Button
        >
      {/if}
      {#if owned}
        <Menu
          nojs
          label={m.buildMore()}
          trigger={{ label: m.buildMore() }}
          items={[
            {
              label: m.collectionDelete(),
              href: route.href({ query: { edit: "1", confirm: "delete" } }),
              icon: Trash2,
              danger: true,
            },
          ]}
        />
      {/if}
    {/snippet}
  </PageHeader>

  {#if failure}
    <Notice tone="danger" role="alert">{failure}</Notice>
  {/if}

  {#if confirmingDelete}
    <Notice
      tone="danger"
      role="alert"
      title={m.collectionDeleteConfirm({ title: collection.title })}
    >
      {m.collectionDeleteConsequence()}
      {#snippet actions()}
        <form method="post">
          <input type="hidden" name="etag" value={etag ?? ""} />
          <Layout pattern="cluster">
            <Button type="submit" name="action" value="delete" variant="danger"
              >{m.collectionDelete()}</Button
            >
            <Button href={route.href({ query: { edit: "1" } })} variant="quiet"
              >{m.commonCancel()}</Button
            >
          </Layout>
        </form>
      {/snippet}
    </Notice>
  {/if}

  {#if removed}
    <Notice role="status">
      {m.collectionRemoved({ title: removed.title })}
      {#snippet actions()}
        <form method="post">
          <input type="hidden" name="action" value="restore" />
          <input type="hidden" name="etag" value={etag ?? ""} />
          <input type="hidden" name="kind" value={removed.target.kind} />
          <input type="hidden" name="target" value={removed.target.id} />
          <input type="hidden" name="note" value={removed.note ?? ""} />
          <input type="hidden" name="restore_before" value={removed.before ?? ""} />
          <Button type="submit" size="sm">{m.commonUndo()}</Button>
        </form>
      {/snippet}
    </Notice>
  {/if}

  {#if editing}
    <Section title={m.collectionSettings()} surface>
      <CollectionSettingsForm
        submitLabel={m.collectionSave()}
        values={collection}
        {etag}
        hiddenProfile={collection.owner === null}
      />
    </Section>
  {/if}

  {#if collection.entries.length === 0}
    <EmptyState
      icon={Library}
      size="page"
      title={m.collectionEmpty()}
      description={owned ? m.collectionEmptyOwner() : undefined}
    >
      {#snippet actions()}
        {#if owned}<Button href={buildsRoute.href()}>{m.favouritesBrowse()}</Button>{/if}
      {/snippet}
    </EmptyState>
  {:else}
    <List as="ol" label={collection.title} divided surface>
      {#each collection.entries as entry, index (entry.id)}
        {@const ids = collection.entries.map((other) => other.id)}
        <CollectionEntry
          {entry}
          edit={editing
            ? {
                etag,
                up: index > 0 ? ids[index - 1] : undefined,
                down: index < ids.length - 1 ? (ids[index + 2] ?? "end") : undefined,
                next: ids[index + 1] ?? null,
              }
            : undefined}
        />
      {/each}
    </List>
  {/if}
</Layout>
