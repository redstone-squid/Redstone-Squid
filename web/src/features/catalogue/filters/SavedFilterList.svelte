<script lang="ts">
  import Bookmark from "@lucide/svelte/icons/bookmark";
  import type { SavedFilterDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { savedFilterRoute, savedFiltersRoute } from "@/navigation/accounts";
  import Button from "@/ui/actions/Button.svelte";
  import VisuallyHidden from "@/ui/content/VisuallyHidden.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import ConfirmForm from "@/ui/patterns/ConfirmForm.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { listingHref, listingLabel } from "./saved-filters";

  /**
   * The visitor's saved filters under the listing each one opens. `confirming` is the ID of the
   * one to ask about deleting in the page, without JavaScript.
   */
  type Props = { saved: SavedFilterDetail[]; confirming?: string };
  let { saved, confirming }: Props = $props();
  const groups = $derived(
    (["builds", "records"] as const)
      .map((listing) => ({
        listing,
        filters: saved.filter((each) => each.filter.listing === listing),
      }))
      .filter(({ filters }) => filters.length > 0),
  );
</script>

{#snippet remove({ id, name }: SavedFilterDetail)}
  <ConfirmForm
    action={savedFiltersRoute.href()}
    fields={{ delete: id }}
    trigger={{
      label: m.savedFiltersDelete(),
      name: `${m.savedFiltersDelete()}: ${name}`,
      variant: "quiet",
      size: "sm",
    }}
    title={m.savedFiltersDeleteTitle({ name })}
    confirmLabel={m.savedFiltersDelete()}
    cancelLabel={m.commonCancel()}
    closeLabel={m.settingsClose()}
    pendingLabel={m.settingsWorking()}
    fallbackHref={savedFiltersRoute.href({ query: { confirm: id } })}
    cancelHref={savedFiltersRoute.href()}
    confirming={confirming === id}
  />
{/snippet}

<Layout pattern="stack" gap="xl">
  <PageHeader title={m.savedFilters()} />
  {#each groups as { listing, filters } (listing)}
    <Section id={listing} title={listingLabel(listing)}>
      <List>
        {#each filters as filter (filter.id)}
          <ListItem title={filter.name} href={listingHref(filter.filter)}>
            {#snippet meta()}
              {#if filter.is_default}<Badge tone="accent">{m.savedFiltersDefaultBadge()}</Badge
                >{/if}
            {/snippet}
            {#snippet trailing()}
              <Button
                size="sm"
                variant="quiet"
                href={savedFilterRoute({ id: filter.id }).href()}
                data-form-dialog
                >{m.savedFiltersEdit()}<VisuallyHidden>: {filter.name}</VisuallyHidden></Button
              >
              {#if confirming !== filter.id}{@render remove(filter)}{/if}
            {/snippet}
            {#if confirming === filter.id}{@render remove(filter)}{/if}
          </ListItem>
        {/each}
      </List>
    </Section>
  {:else}
    <EmptyState
      icon={Bookmark}
      size="page"
      title={m.savedFiltersEmpty()}
      description={m.savedFiltersEmptyDetail()}
    />
  {/each}
</Layout>
