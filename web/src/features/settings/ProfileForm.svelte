<script lang="ts">
  import { onMount } from "svelte";
  import type { IdentityDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import ListField from "@/ui/forms/ListField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { identityName, providerLabel } from "./presentation";

  type Link = { label: string; url: string };
  /** The form's values as text, from the saved profile or from a submit that failed. */
  export type ProfileValues = {
    display_name: string;
    pronouns: string;
    bio: string;
    links: Link[];
    /** The identity whose picture is shown, as an id, or "" for none. */
    avatar: string;
  };

  /**
   * The public profile form: picture, display name, pronouns, bio and links. It posts the
   * account's `etag`, so a profile changed elsewhere meanwhile is not overwritten.
   *
   * Without JavaScript the links end in one blank row for a new link. Hydrated, rows are added
   * and removed in place, and leaving with unsaved changes asks first.
   */
  type Props = {
    /** The saved profile. */
    saved: ProfileValues;
    /** What the form starts with, when a submit failed. */
    typed?: ProfileValues | null;
    identities: IdentityDetail[];
    /** The saved picture, shown beside the choice. */
    avatarUrl: string | null;
    /** The name the public page shows, for the picture's initials. */
    name: string;
    etag: string;
    error?: string | null;
    /** Messages for the fields the API rejected, keyed by its field id. */
    fields?: Record<string, string>;
  };
  let {
    saved,
    typed = null,
    identities,
    avatarUrl,
    name,
    etag,
    error = null,
    fields = {},
  }: Props = $props();

  const MAX_LINKS = 10;
  // The form starts from the server's values and then belongs to the visitor.
  // svelte-ignore state_referenced_locally
  const { links: initialLinks, ...initial } = typed ?? saved;
  const current = $state({ ...initial });
  let links = $state<Link[]>([
    ...initialLinks.map((link) => ({ ...link })),
    ...(initialLinks.length < MAX_LINKS ? [blank()] : []),
  ]);
  let hydrated = $state(false);
  let submitting = false;

  function blank(): Link {
    return { label: "", url: "" };
  }
  const filled = (link: Link) => link.label.trim() !== "" || link.url.trim() !== "";
  // Named one by one, so both sides list the fields in the same order.
  const snapshot = (profile: ProfileValues) =>
    JSON.stringify([
      profile.display_name,
      profile.pronouns,
      profile.bio,
      profile.avatar,
      profile.links.filter(filled).map((link) => [link.label, link.url]),
    ]);
  const dirty = $derived(hydrated && snapshot({ ...current, links }) !== snapshot(saved));

  onMount(() => {
    // Hydrated, the add button makes rows, so the spare blank row would only be clutter.
    links = links.filter(filled);
    hydrated = true;
  });

  const pictures = $derived(identities.filter((identity) => identity.provider !== "bedrock"));
  const avatarOptions = $derived([
    { value: "", label: m.settingsProfilePictureNone() },
    ...pictures.map((identity) => ({
      value: String(identity.id),
      label: `${providerLabel(identity.provider)} · ${identityName(identity)}`,
    })),
  ]);
  const linkError = (index: number, part: "label" | "url") => fields[`links/${index}/${part}`];
</script>

{#snippet linkRow(link: Link, index: number)}
  <Layout pattern="cluster" align="start">
    <TextField
      name="link_label"
      label={m.settingsProfileLinkLabel()}
      placeholder={m.settingsProfileLinkLabelExample()}
      maxlength={32}
      width="sm"
      error={linkError(index, "label")}
      bind:value={link.label}
    />
    <TextField
      name="link_url"
      label={m.settingsProfileLinkUrl()}
      inputmode="url"
      placeholder={m.settingsUrlExample()}
      maxlength={2048}
      class="min-w-0 flex-1"
      error={linkError(index, "url")}
      bind:value={link.url}
    />
  </Layout>
{/snippet}

<svelte:window
  onbeforeunload={(event) => {
    if (dirty && !submitting) event.preventDefault();
  }}
  onpageshow={() => (submitting = false)}
/>

<form method="post" onsubmit={() => (submitting = true)}>
  <input type="hidden" name="intent" value="profile" />
  <input type="hidden" name="etag" value={etag} />
  <Layout pattern="stack" gap="lg">
    {#if error !== null}<Notice tone="danger" role="alert">{error}</Notice>{/if}
    <Layout pattern="cluster" gap="md" align="end" wrap={false}>
      <Avatar
        src={current.avatar === saved.avatar ? avatarUrl : null}
        name={current.display_name === "" ? name : current.display_name}
        size="lg"
      />
      <SelectField
        name="avatar"
        label={m.settingsProfilePicture()}
        options={avatarOptions}
        bind:value={current.avatar}
        width="md"
        class="min-w-0 flex-1"
      />
    </Layout>
    <TextField
      name="display_name"
      label={m.settingsProfileDisplayName()}
      hint={m.settingsProfileDisplayNameHint()}
      maxlength={64}
      counter
      autocomplete="nickname"
      error={fields.display_name}
      bind:value={current.display_name}
    />
    <TextField
      name="pronouns"
      label={m.settingsProfilePronouns()}
      detail={m.settingsOptional()}
      placeholder={m.settingsProfilePronounsExample()}
      maxlength={40}
      width="md"
      error={fields.pronouns}
      bind:value={current.pronouns}
    />
    <TextareaField
      name="bio"
      label={m.settingsProfileBio()}
      detail={m.settingsOptional()}
      maxlength={500}
      rows={4}
      counter
      autosize
      error={fields.bio}
      bind:value={current.bio}
    />
    {#if hydrated}
      <ListField
        label={m.settingsProfileLinks()}
        error={fields.links}
        bind:items={links}
        newItem={blank}
        max={MAX_LINKS}
        reorderable
        labels={{
          add: m.settingsProfileLinkAdd(),
          remove: (row) => m.settingsProfileLinkRemove({ row }),
          moveUp: (row) => m.settingsProfileLinkUp({ row }),
          moveDown: (row) => m.settingsProfileLinkDown({ row }),
          rowLabel: (n) => m.settingsProfileLinkRow({ n }),
          removed: (n) => m.settingsProfileLinkRemoved({ n }),
        }}
      >
        {#snippet row(link: Link, index: number)}{@render linkRow(link, index)}{/snippet}
      </ListField>
    {:else}
      <FieldGroup label={m.settingsProfileLinks()} error={fields.links}>
        <Layout pattern="stack" gap="md">
          {#each links as link, index (index)}{@render linkRow(link, index)}{/each}
        </Layout>
      </FieldGroup>
    {/if}
    <FormActions note={dirty ? m.settingsUnsaved() : undefined}>
      {#snippet primary()}
        <Button type="submit" variant="primary">{m.settingsProfileSave()}</Button>
      {/snippet}
    </FormActions>
  </Layout>
</form>
