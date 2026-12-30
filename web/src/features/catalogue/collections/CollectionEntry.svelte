<script lang="ts">
  import ArrowDown from "@lucide/svelte/icons/arrow-down";
  import ArrowUp from "@lucide/svelte/icons/arrow-up";
  import GripVertical from "@lucide/svelte/icons/grip-vertical";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import type {
    CollectionItem,
    CollectionPerson,
    CollectionRecord,
    CollectionTag,
    PublicBuildSummary,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { creatorRoute } from "@/navigation/accounts";
  import { tagRoute } from "@/navigation/tags";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildLabel from "@/features/catalogue/builds/BuildLabel.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import RecordHolder from "@/features/catalogue/records/RecordHolder.svelte";
  import { buildHref, buildName, holderBuild } from "@/features/catalogue/builds/presentation";
  import { recordHref } from "@/features/catalogue/records/presentation";

  /**
   * One entry of a collection as its catalogue row, with the owner's note under it. Builds are
   * the common case, so only records, creators and tags name their kind. An entry whose item
   * stopped being public reaches only the owner, as "No longer available".
   *
   * `edit` adds the owner's controls, each a POST form to the collection page: the note, Move
   * up and Move down (`up` and `down` are the entries to move before, or `end`; undefined at
   * either end), and Remove, which carries what the page needs to offer the entry back.
   * `draggable` adds a handle the hydrated page drags by; keyboards use the move buttons.
   * `noteSaved` says under the note that it was just saved.
   */
  type Props = {
    entry: CollectionItem;
    edit?: {
      etag: string;
      up?: string;
      down?: string;
      next: string | null;
      draggable?: boolean;
      noteSaved?: boolean;
    };
  };
  let { entry, edit }: Props = $props();

  // The field keeps its own text: a save that finishes while the owner types on answers with
  // the older note.
  // svelte-ignore state_referenced_locally
  let note = $state(entry.note ?? "");

  const target = $derived(entry.target);
  const build = $derived(target?.kind === "build" ? (entry.card as PublicBuildSummary) : null);
  const record = $derived(target?.kind === "record" ? (entry.card as CollectionRecord) : null);
  const person = $derived(target?.kind === "creator" ? (entry.card as CollectionPerson) : null);
  const tag = $derived(target?.kind === "tag" ? (entry.card as CollectionTag) : null);
  const recordLink = $derived(
    record && target ? { ...record, record_id: Number(target.id) } : null,
  );
  const title = $derived(
    build
      ? buildName(build)
      : record
        ? record.catalogue_name.inline
        : person
          ? (person.name ?? m.creatorUnnamed())
          : tag
            ? tag.name
            : m.collectionUnavailable(),
  );
  const href = $derived(
    build
      ? buildHref(build.id)
      : recordLink
        ? recordHref(recordLink)
        : person
          ? creatorRoute({ id: person.id }).href()
          : tag
            ? tagRoute({ slug: tag.slug }).href()
            : undefined,
  );
  const kindLabel = $derived(
    record
      ? m.collectionKindRecord()
      : person
        ? m.collectionKindCreator()
        : tag
          ? m.collectionKindTag()
          : null,
  );
</script>

{#snippet buildTitle()}{#if build}<BuildLabel {build} />{/if}{/snippet}
{#snippet leading()}
  <Layout pattern="cluster" gap="xs" wrap={false}>
    {#if edit?.draggable === true}
      <span
        draggable="true"
        data-drag-handle
        aria-hidden="true"
        class="relative z-sticky hidden size-8 cursor-grab items-center justify-center text-fg-muted active:cursor-grabbing @sm:flex"
        ><GripVertical class="size-4" /></span
      >
    {/if}
    {#if build}
      <BuildPreview
        href={buildHref(build.id)}
        {build}
        thumbnail="wide"
        class="w-14 rounded-xs @sm:w-24"
      />
    {:else if record?.holders[0]}
      <BuildPreview
        build={holderBuild(record.holders[0])}
        thumbnail="wide"
        class="w-14 rounded-xs @sm:w-24"
      />
    {:else if person}
      <Avatar src={person.avatar_url} name={title} />
    {/if}
  </Layout>
{/snippet}
{#snippet headline()}
  {#if record?.deciding_value}
    <Text as="span" size="sm" weight="semibold" numeric>{record.deciding_value.display}</Text>
  {/if}
{/snippet}

<ListItem
  id={`entry-${entry.id}`}
  title={build ? buildTitle : title}
  {href}
  description={tag?.definition?.split("\n")[0]}
  leading={build || record?.holders[0] || person || edit?.draggable === true ? leading : undefined}
  trailing={record?.deciding_value ? headline : undefined}
>
  {#if kindLabel}<Text size="xs" tone="muted">{kindLabel}</Text>{/if}
  {#if build && build.creators.length > 0}<CreatorLinks creators={build.creators} />{/if}
  {#if record && record.holders.length > 0}
    <RecordHolder holders={record.holders.map(holderBuild)} linked={false} />
  {/if}
  {#if edit}
    <Layout pattern="stack" gap="xs">
      <form method="post">
        <input type="hidden" name="action" value="note" />
        <input type="hidden" name="etag" value={edit.etag} />
        <input type="hidden" name="entry_id" value={entry.id} />
        <Layout pattern="stack" gap="xs">
          <TextareaField
            name="note"
            label={m.collectionNote()}
            bind:value={note}
            maxlength={4000}
            autosize
          />
          <!-- Leaving the field saves it. -->
          <div class="not-noscript:hidden">
            <Button type="submit" size="sm">{m.collectionNoteSave()}</Button>
          </div>
          {#if edit.noteSaved === true}
            <Text size="sm" tone="muted">{m.settingsSaved()}</Text>
          {/if}
        </Layout>
      </form>
      <form method="post">
        <input type="hidden" name="etag" value={edit.etag} />
        <input type="hidden" name="entry_id" value={entry.id} />
        <input type="hidden" name="kind" value={target?.kind ?? ""} />
        <input type="hidden" name="target" value={target?.id ?? ""} />
        <input type="hidden" name="title" value={title} />
        <input type="hidden" name="note" value={entry.note ?? ""} />
        <input type="hidden" name="restore_before" value={edit.next ?? ""} />
        <Layout pattern="cluster" gap="xs">
          <IconButton
            type="submit"
            name="move"
            value={edit.up}
            disabled={edit.up === undefined}
            icon={ArrowUp}
            size="sm"
            variant="quiet"
            label={m.collectionMoveUp({ title })}
          />
          <IconButton
            type="submit"
            name="move"
            value={edit.down}
            disabled={edit.down === undefined}
            icon={ArrowDown}
            size="sm"
            variant="quiet"
            label={m.collectionMoveDown({ title })}
          />
          <IconButton
            type="submit"
            name="action"
            value="remove"
            icon={Trash2}
            size="sm"
            variant="quiet"
            label={m.collectionRemove({ title })}
          />
        </Layout>
      </form>
    </Layout>
  {:else if entry.note !== null}
    <Text class="whitespace-pre-line">{entry.note}</Text>
  {/if}
</ListItem>
