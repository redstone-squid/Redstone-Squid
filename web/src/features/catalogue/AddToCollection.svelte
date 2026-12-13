<script lang="ts">
  import type { CollectionSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import { collectionVisibilityLabel } from "./presentation";

  /**
   * Every collection of the visitor's, checked when it holds the item, and a field naming a new
   * one to create with the item in it. Saving posts the whole set and returns to `back`.
   */
  type Props = { collections: CollectionSummary[]; back: string; failure: string | null };
  let { collections, back, failure }: Props = $props();
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader title={m.collectionsAdd()} />
  {#if failure}<Notice tone="danger" role="alert">{failure}</Notice>{/if}
  <form method="post">
    <input type="hidden" name="return" value={back} />
    <Layout pattern="stack" gap="lg">
      {#if collections.length > 0}
        {#each collections as item (item.id)}
          <input
            type="hidden"
            name="original"
            value={`${item.id}:${item.revision}:${item.entry_id ?? ""}`}
          />
        {/each}
        <ChoiceGroup
          type="checkbox"
          name="collection"
          label={m.collectionsTitle()}
          value={collections.filter((item) => item.entry_id !== null).map((item) => item.id)}
          options={collections.map((item) => ({
            value: item.id,
            label: item.title,
            description: `${m.collectionEntryCount({ count: item.entry_count })} · ${collectionVisibilityLabel(item.visibility)}`,
          }))}
          search={collections.length > 8
            ? { label: m.collectionsFilter(), empty: m.collectionsFilterEmpty() }
            : undefined}
        />
      {/if}
      <TextField
        name="title"
        label={collections.length > 0 ? m.collectionsNewOr() : m.collectionsNew()}
        hint={m.collectionsNewHint()}
        maxlength={160}
      />
      <FormActions>
        {#snippet primary()}<Button type="submit" variant="primary">{m.collectionsSave()}</Button
          >{/snippet}
        {#snippet secondary()}<Button href={back}>{m.commonCancel()}</Button>{/snippet}
      </FormActions>
    </Layout>
  </form>
</Layout>
