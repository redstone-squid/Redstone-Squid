<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Library from "@lucide/svelte/icons/library";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import { onMount, tick, type Snippet } from "svelte";
  import { ApiError, type ApiResult } from "@/api-client/api-error";
  import { BrowserApi, errorMessage } from "@/api-client/mutation";
  import {
    collectionsEntriesAdd,
    collectionsEntriesMove,
    collectionsEntriesNote,
    collectionsEntriesRemove,
    collectionsUpdate,
  } from "@/generated/sdk.gen";
  import type {
    CatalogueTarget,
    CollectionDetail,
    CollectionVisibility,
    CreatorTarget,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { collectionRoute, creatorRoute } from "@/navigation/accounts";
  import { signInRoute } from "@/navigation/site";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import { announce } from "@/ui/feedback/announcer";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import { showToast } from "@/ui/feedback/toast";
  import Layout from "@/ui/layout/Layout.svelte";
  import { focusAfterRemoval } from "@/ui/lib/focus";
  import { isPlainClick } from "@/ui/lib/navigation";
  import ConfirmForm from "@/ui/patterns/ConfirmForm.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildsRoute } from "@/features/catalogue/builds/builds-route";
  import CollectionEntry from "./CollectionEntry.svelte";
  import CollectionSettingsForm from "./CollectionSettingsForm.svelte";
  import { collectionVisibilityLabel } from "./presentation";
  import { linkPreview } from "@/features/catalogue/links";

  /**
   * A collection: its entries in the owner's order, each with the owner's note. The owner's
   * `editing` view keeps that layout and adds the settings form and each entry's controls, all
   * POST forms to this page that send `etag`. `removed` is the entry the last form removed,
   * offered back; `confirmingDelete` asks in the page before deleting, for visitors without
   * JavaScript.
   * `share` is the copy-link button, for collections others can open.
   *
   * Hydrated in edit mode with `apiBaseUrl`, the page sends those same forms to the API itself
   * and keeps the collection current, saves a note when its field loses focus, and lets entries
   * be dragged into place. Deleting still posts, since it leaves the page.
   */
  type Props = {
    collection: CollectionDetail;
    editing: boolean;
    confirmingDelete: boolean;
    failure: string | null;
    removed: {
      target: CatalogueTarget | CreatorTarget;
      note: string | null;
      title: string;
      before: string | null;
    } | null;
    share?: Snippet;
    apiBaseUrl?: string;
  };
  let props: Props = $props();

  // The props seed the page; once hydrated, each write's response replaces them.
  let collection = $derived(props.collection);
  const owned = $derived(collection.owned);
  const editing = $derived(owned && props.editing);
  const entryIds = $derived(collection.entries.map(({ id }) => id));
  // Proxies can rewrite the response ETag when compressing the collection.
  const etag = $derived(`"collection-${collection.id}-r${collection.revision}"`);
  let failure = $derived(props.failure);
  let removed = $derived(props.removed);
  let sessionEnded = $state(false);
  let pending: Promise<void> | undefined;
  let finishing = $state(false);
  // False in the server's HTML, so the forms post until the island takes over.
  let live = $state(false);
  /** The entry whose note was saved last, which says so. */
  let savedNote = $state<string | null>(null);
  onMount(() => {
    live = props.apiBaseUrl !== undefined;
    // Notes typed and left before this hydrated.
    void tick().then(() => {
      for (const field of document.querySelectorAll<HTMLTextAreaElement>("textarea[name=note]")) {
        const stored = collection.entries.find(({ id }) => id === entryOf(field))?.note ?? "";
        if (live && field !== document.activeElement && field.value.trim() !== stored)
          field.form?.requestSubmit();
      }
    });
  });
  const api = $derived(props.apiBaseUrl === undefined ? null : new BrowserApi(props.apiBaseUrl));
  const route = $derived(collectionRoute({ id: collection.id }));
  const path = $derived({ collection_id: collection.id });

  async function send(
    call: (headers: Record<string, string>) => Promise<ApiResult<CollectionDetail>>,
  ): Promise<CollectionDetail> {
    if (api === null) throw new ApiError(503);
    const result = await api.mutate(call, { idempotencyKey: crypto.randomUUID(), etag });
    collection = result.data;
    return result.data;
  }

  async function apply(data: FormData): Promise<void> {
    const text = (name: string) => {
      const value = data.get(name);
      return typeof value === "string" ? value.trim() : "";
    };
    const client = api?.client;
    const entry_id = text("entry_id");
    const move = data.get("move");
    switch (move === null ? text("action") : "move") {
      case "settings": {
        await send((headers) =>
          collectionsUpdate({
            client,
            headers,
            path,
            body: {
              title: text("title"),
              description: text("description") === "" ? null : text("description"),
              visibility: text("visibility") as CollectionVisibility,
            },
          }),
        );
        return;
      }
      case "note": {
        const note = text("note");
        if (note === (collection.entries.find(({ id }) => id === entry_id)?.note ?? "")) return;
        await send((headers) =>
          collectionsEntriesNote({
            client,
            headers,
            path: { ...path, entry_id },
            body: { note: note === "" ? null : note },
          }),
        );
        savedNote = entry_id;
        announce(m.settingsSaved());
        return;
      }
      case "move": {
        await moveEntry(entry_id, move === "end" || typeof move !== "string" ? null : move);
        return;
      }
      case "remove": {
        const index = entryIds.indexOf(entry_id);
        const entry = collection.entries[index];
        if (!entry) return;
        const before = entryIds[index + 1] ?? null;
        await send((headers) =>
          collectionsEntriesRemove({ client, headers, path: { ...path, entry_id } }),
        );
        removed = entry.target
          ? { target: entry.target, note: entry.note, title: text("title"), before }
          : null;
        return;
      }
      case "restore": {
        if (removed === null) return;
        const { target, note, before } = removed;
        await send((headers) =>
          collectionsEntriesAdd({
            client,
            headers,
            path,
            body: { target, note, before_entry_id: before },
          }),
        );
        removed = null;
        return;
      }
      default: {
        throw new ApiError(400);
      }
    }
  }

  function moveEntry(entry_id: string, before: string | null) {
    return send((headers) =>
      collectionsEntriesMove({
        client: api?.client,
        headers,
        path: { ...path, entry_id },
        body: { before_entry_id: before },
      }),
    );
  }

  function run(work: () => Promise<unknown>) {
    // A note can autosave just before another edit. Each write needs the preceding ETag.
    const operation = (pending ?? Promise.resolve()).then(async () => {
      try {
        if (sessionEnded) return;
        failure = null;
        await work();
      } catch (caught) {
        const error = ApiError.from(caught);
        sessionEnded = error.status === 401;
        failure = sessionEnded ? m.errorSignedOut() : errorMessage(error);
      } finally {
        if (pending === operation) pending = undefined;
      }
    });
    pending = operation;
  }

  // Clicking Done blurs the note field and starts its save just before the click arrives.
  function finish(event: MouseEvent) {
    if (!pending || !isPlainClick(event)) return;
    event.preventDefault();
    finishing = true;
    void pending.then(() => {
      finishing = false;
      if (!pending && failure === null) location.assign(route.href());
    });
  }

  function onsubmit(event: SubmitEvent) {
    const form = event.target;
    if (!live || !(form instanceof HTMLFormElement)) return;
    const data = new FormData(form, event.submitter);
    event.preventDefault();
    const { submitter } = event;
    run(async () => {
      const before = entryIds;
      try {
        await apply(data);
      } finally {
        await tick();
        if (submitter instanceof HTMLButtonElement) keepFocus(submitter, before);
      }
    });
  }

  // Moving or removing the pressed button's row drops focus to the page. Put it back where the
  // owner was working, unless they have moved on.
  function keepFocus(pressed: HTMLButtonElement, before: string[]) {
    const { activeElement } = document;
    if (activeElement !== document.body && activeElement !== pressed) return;
    if (pressed.isConnected) {
      // At either end of the list the pressed arrow is disabled, but the other one is not.
      const next = pressed.disabled
        ? pressed.form?.querySelector<HTMLElement>("button[name=move]:enabled")
        : pressed;
      next?.focus();
      return;
    }
    // Removing or restoring one entry shifts the rest by one place.
    const longer = before.length > entryIds.length ? before : entryIds;
    const changed = longer.findIndex((_, index) => before[index] !== entryIds[index]);
    focusAfterRemoval(
      [...document.querySelectorAll<HTMLElement>('[id^="entry-"] button[value="remove"]')],
      changed,
      document.querySelector("h1"),
    );
  }

  // The notice stays the same element from one removal to the next, so show it for each.
  $effect(() => {
    if (removed === null) return;
    const notice = document.querySelector<HTMLElement>("#main-content [data-outcome]");
    if (notice !== null) showToast(notice);
  });

  // A note saves when its field loses focus.
  function onfocusout(event: FocusEvent) {
    const field = event.target;
    if (!live || !(field instanceof HTMLTextAreaElement) || field.name !== "note") return;
    field.form?.requestSubmit();
  }

  let dragged = $state<string | null>(null);
  const entryOf = (node: EventTarget | null) =>
    node instanceof Element
      ? (node.closest("li[id^='entry-']")?.id.slice("entry-".length) ?? null)
      : null;

  // Only the handle starts a move; dragging a link inside the row drags the link.
  function ondragstart(event: DragEvent) {
    const handle =
      event.target instanceof Element ? event.target.closest("[data-drag-handle]") : null;
    dragged = entryOf(handle);
    if (dragged !== null) event.dataTransfer?.setData("text/plain", dragged);
  }

  function ondragover(event: DragEvent) {
    if (dragged !== null && entryOf(event.target) !== null) event.preventDefault();
  }

  // A drag cancelled or dropped elsewhere must not leave its entry to the next thing dropped here.
  function ondragend() {
    dragged = null;
  }

  // Dropping on an entry puts the dragged one where that entry was.
  function ondrop(event: DragEvent) {
    const over = entryOf(event.target);
    const moving = dragged;
    dragged = null;
    if (moving === null || over === null || over === moving) return;
    event.preventDefault();
    run(async () => {
      const from = entryIds.indexOf(moving);
      const to = entryIds.indexOf(over);
      if (from < 0 || to < 0) return;
      await moveEntry(moving, from < to ? (entryIds[to + 1] ?? null) : over);
    });
  }
</script>

{#snippet confirmDelete()}
  <ConfirmForm
    action={route.href({ query: { edit: "1" } })}
    fields={{ action: "delete", etag }}
    trigger={{ label: m.collectionDelete(), variant: "quiet", icon: Trash2 }}
    title={m.collectionDeleteConfirm({ title: collection.title })}
    description={m.collectionDeleteConsequence()}
    confirmLabel={m.collectionDelete()}
    cancelLabel={m.commonCancel()}
    closeLabel={m.collectionsClose()}
    pendingLabel={m.settingsWorking()}
    fallbackHref={route.href({ query: { edit: "1", confirm: "delete" } })}
    cancelHref={route.href({ query: { edit: "1" } })}
    confirming={props.confirmingDelete}
  />
{/snippet}

<Layout pattern="stack" gap="xl">
  <PageHeader title={collection.title} description={collection.description ?? undefined}>
    {#snippet meta()}
      {#if collection.owner}
        <Link
          href={creatorRoute({ id: collection.owner.id }).href()}
          hoverCard={linkPreview.creator({
            name: collection.owner.name ?? "",
            creator_id: collection.owner.id,
          })}
          >{m.collectionBy({
            name: collection.owner.name ?? m.creatorUnnamed(),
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
      {#if editing}
        <Button
          href={route.href()}
          variant="primary"
          icon={Check}
          onclick={finish}
          pending={finishing}
          pendingLabel={m.commonSaving()}>{m.collectionDone()}</Button
        >
      {:else if owned}
        <Button
          href={route.href({ query: { edit: "1" } })}
          variant="primary"
          icon={Pencil}
          data-hotkey="e">{m.collectionEdit()}</Button
        >
      {/if}
      {#if collection.visibility !== "private"}{@render props.share?.()}{/if}
      {#if editing}
        {#if !props.confirmingDelete}{@render confirmDelete()}{/if}
      {/if}
    {/snippet}
  </PageHeader>

  {#if failure}
    <Notice tone="danger" role="alert">
      {failure}
      {#snippet actions()}
        {#if sessionEnded}
          <Link
            href={signInRoute.href({
              query: { return: route.href({ query: { edit: "1" } }), reauth: "1" },
            })}>{m.signInTitle()}</Link
          >
        {/if}
      {/snippet}
    </Notice>
  {/if}

  {#if editing && props.confirmingDelete}{@render confirmDelete()}{/if}

  {#if removed}
    <div role="presentation" class="contents" {onsubmit}>
      <Notice outcome role="status">
        {m.collectionRemoved({ title: removed.title })}
        {#snippet actions()}
          <form method="post">
            <input type="hidden" name="action" value="restore" />
            <input type="hidden" name="etag" value={etag} />
            <input type="hidden" name="kind" value={removed?.target.kind ?? ""} />
            <input type="hidden" name="target" value={removed?.target.id ?? ""} />
            <input type="hidden" name="note" value={removed?.note ?? ""} />
            <input type="hidden" name="restore_before" value={removed?.before ?? ""} />
            <Button type="submit" size="sm">{m.commonUndo()}</Button>
          </form>
        {/snippet}
      </Notice>
    </div>
  {/if}

  {#if editing}
    <Section title={m.collectionSettings()} panel>
      <div role="presentation" {onsubmit}>
        <CollectionSettingsForm
          submitLabel={m.collectionSave()}
          values={collection}
          {etag}
          hiddenProfile={collection.owner === null}
        />
      </div>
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
    <!-- Forms and drags inside bubble here, so one handler serves every entry. -->
    <div
      data-list
      role="presentation"
      {onsubmit}
      {onfocusout}
      {ondragstart}
      {ondragover}
      {ondragend}
      {ondrop}
    >
      <List as="ol" label={collection.title}>
        {#each collection.entries as entry, index (entry.id)}
          <CollectionEntry
            {entry}
            edit={editing
              ? {
                  etag,
                  up: entryIds[index - 1],
                  down: index < entryIds.length - 1 ? (entryIds[index + 2] ?? "end") : undefined,
                  next: entryIds[index + 1] ?? null,
                  draggable: live,
                  noteSaved: savedNote === entry.id,
                }
              : undefined}
          />
        {/each}
      </List>
    </div>
  {/if}
</Layout>
