<script lang="ts">
  import type { CatalogueListing } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import { listingLabel } from "./saved-filters";

  /** Names a filter and chooses whether it opens its listing. An `existing` one can be deleted. */
  type Props = {
    listing: CatalogueListing;
    name: string;
    isDefault: boolean;
    existing?: boolean;
    /** Where Cancel goes. */
    back: string;
    failure: string | null;
  };
  let { listing, name, isDefault, existing = false, back, failure }: Props = $props();
  const place = $derived({ listing: listingLabel(listing) });
</script>

{#snippet remove()}
  <Button type="submit" name="action" value="delete" variant="danger" formnovalidate
    >{m.savedFiltersDelete()}</Button
  >
{/snippet}

<Layout pattern="stack" gap="xl">
  <PageHeader title={existing ? m.savedFiltersEditTitle() : m.savedFiltersNew()} />
  {#if failure}<Notice tone="danger" role="alert">{failure}</Notice>{/if}
  <form method="post">
    <Layout pattern="stack" gap="md">
      <TextField
        name="name"
        label={m.savedFiltersName()}
        hint={existing ? undefined : m.savedFiltersNameHint()}
        value={name}
        required
        maxlength={80}
      />
      <CheckField
        name="default"
        label={m.savedFiltersDefault(place)}
        hint={m.savedFiltersDefaultHint(place)}
        checked={isDefault}
      />
      <FormActions destructive={existing ? remove : undefined}>
        {#snippet primary()}<Button type="submit" name="action" value="save" variant="primary"
            >{m.savedFiltersSubmit()}</Button
          >{/snippet}
        {#snippet secondary()}<Button href={back}>{m.commonCancel()}</Button>{/snippet}
      </FormActions>
    </Layout>
  </form>
</Layout>
