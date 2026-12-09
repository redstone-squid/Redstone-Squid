<script lang="ts">
  import type { CollectionVisibility } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * A collection's title, description and visibility, posted to `action` with `submitLabel`.
   * Editing sends the collection's `etag`. `hiddenProfile` says the owner's profile is hidden,
   * so Public lists the collection nowhere.
   */
  type Props = {
    action?: string;
    submitLabel: string;
    values?: { title: string; description: string | null; visibility: CollectionVisibility };
    etag?: string | null;
    hiddenProfile?: boolean;
  };
  let { action, submitLabel, values, etag, hiddenProfile = false }: Props = $props();
  const options = $derived([
    { value: "private", label: m.collectionPrivate(), description: m.collectionPrivateHint() },
    { value: "unlisted", label: m.collectionUnlisted(), description: m.collectionUnlistedHint() },
    {
      value: "public",
      label: m.collectionPublic(),
      description: hiddenProfile ? m.collectionPublicHiddenHint() : m.collectionPublicHint(),
    },
  ]);
</script>

<form method="post" {action}>
  <input type="hidden" name="action" value={etag === undefined ? "create" : "settings"} />
  <input type="hidden" name="etag" value={etag ?? ""} />
  <Layout pattern="stack" gap="md">
    <TextField
      name="title"
      label={m.collectionTitle()}
      value={values?.title ?? ""}
      required
      maxlength={160}
    />
    <TextareaField
      name="description"
      label={m.collectionDescription()}
      value={values?.description ?? ""}
      maxlength={500}
      counter
    />
    <ChoiceGroup
      name="visibility"
      label={m.collectionVisibility()}
      value={values?.visibility ?? "private"}
      {options}
    />
    <FormActions>
      {#snippet primary()}<Button type="submit" variant="primary">{submitLabel}</Button>{/snippet}
    </FormActions>
  </Layout>
</form>
