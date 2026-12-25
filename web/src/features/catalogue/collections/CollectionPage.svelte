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
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { focusAfterRemoval } from "@/ui/lib/focus";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildsRoute } from "@/features/catalogue/builds/builds-route";
  import CollectionEntry from "./CollectionEntry.svelte";
  import CollectionSettingsForm from "./CollectionSettingsForm.svelte";
  import { collectionVisibilityLabel } from "./visibility";
  import { linkPreview } from "@/features/catalogue/links";

  /**
   * A collection: its entries in the owner's order, each with the owner's note. The owner's
   * `editing` view keeps that layout and adds the settings form and each entry's controls, all
   * POST forms to this page that send `etag`. `removed` is the entry the last form removed,
   * offered back; `confirmingDelete` asks the owner to confirm deleting the collection.
   * `share` is the copy-link button, for collections others can open.
   *
   * Hydrated in edit mode with `apiBaseUrl`, the page sends those same forms to the API itself
   * and keeps the collection current, saves a note when its field loses focus, and lets entries
   * be dragged into place. Deleting still posts, since it leaves the page.
   */
  type Props = {
    collection: CollectionDetail;
    owned: boolean;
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
  const { owned, editing, confirmingDelete, share } = $derived(props);

  // The props seed the page; once hydrated, each write's response replaces them.
  let collection = $derived(props.collection);
  // Proxies can rewrite the response ETag when compressing the collection.
  const etag = $derived(`"collection-${collection.id}-r${collection.revision}"`);
  let failure = $derived(props.failure);
  let removed = $derived(props.removed);
  let sessionEnded = $state(false);
  let pending = Promise.resolve();
  // False in the server's HTML, so the forms post until the island takes over.
  let live = $state(false);
  onMount(() => {
    live = props.apiBaseUrl !== undefined;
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
        return;
      }
      case "move": {
        await moveEntry(entry_id, move === "end" || typeof move !== "string" ? null : move);
        return;
      }
      case "remove": {
        const index = collection.entries.findIndex((entry) => entry.id === entry_id);
        const note = collection.entries[index]?.note ?? null;
        const before = collection.entries[index + 1]?.id ?? null;
        await send((headers) =>
          collectionsEntriesRemove({ client, headers, path: { ...path, entry_id } }),
        );
        const kind = text("kind");
        const id = text("target");
        let target: CatalogueTarget | CreatorTarget | null = null;
        if (kind === "creator") target = { kind, id };
        else if (kind === "build" || kind === "record" || kind === "tag")
          target = { kind, id: Number(id) };
        if (target !== null)
          removed = {
            target,
            note,
            title: text("title"),
            before,
          };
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
    pending = pending.then(async () => {
      if (sessionEnded) return;
      failure = null;
      try {
        await work();
      } catch (caught) {
        const error = ApiError.from(caught);
        sessionEnded = error.status === 401;
        failure = sessionEnded ? m.errorSignedOut() : errorMessage(error);
      }
    });
  }

  function onsubmit(event: SubmitEvent) {
    const form = event.target;
    if (!live || !(form instanceof HTMLFormElement)) return;
    const data = new FormData(form, event.submitter);
    if (data.get("action") === "delete") return;
    event.preventDefault();
    const { submitter } = event;
    run(async () => {
      const before = collection.entries.map(({ id }) => id);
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
    const after = collection.entries.map(({ id }) => id);
    // The entry now missing, or the one Undo brought back.
    const changed =
      after.length < before.length
        ? before.findIndex((id) => !after.includes(id))
        : after.findIndex((id) => !before.includes(id));
    focusAfterRemoval(
      after.map((id) => document.querySelector<HTMLElement>(`#entry-${id} button[value=remove]`)),
      changed,
      document.querySelector("h1"),
    );
  }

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
    run(() => {
      const ids = collection.entries.map((entry) => entry.id);
      const before =
        ids.indexOf(moving) < ids.indexOf(over) ? (ids[ids.indexOf(over) + 1] ?? null) : over;
      return moveEntry(moving, before);
    });
  }
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader title={collection.title} description={collection.description ?? undefined}>
    {#snippet meta()}
      {#if collection.owner}
        <Link
          href={creatorRoute({ id: collection.owner.id }).href()}
          hoverCard={linkPreview.creator({
            name: collection.owner.name ?? "",
            account_id: collection.owner.id,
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
      {#if owned && editing}
        <Button href={route.href()} variant="primary" icon={Check}>{m.collectionDone()}</Button>
      {:else if owned}
        <Button
          href={route.href({ query: { edit: "1" } })}
          variant="primary"
          icon={Pencil}
          data-hotkey="e">{m.collectionEdit()}</Button
        >
      {/if}
      {#if collection.visibility !== "private"}{@render share?.()}{/if}
      {#if owned && editing}
        <Button
          href={route.href({ query: { edit: "1", confirm: "delete" } })}
          variant="quiet"
          icon={Trash2}>{m.collectionDelete()}</Button
        >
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
              query: { redirect_to: route.href({ query: { edit: "1" } }), reauth: "1" },
            })}>{m.signInTitle()}</Link
          >
        {/if}
      {/snippet}
    </Notice>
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
          <input type="hidden" name="etag" value={etag} />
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
    <div role="presentation" {onsubmit}>
      <Notice role="status">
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
    <Section title={m.collectionSettings()} surface>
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
                  draggable: live,
                }
              : undefined}
          />
        {/each}
      </List>
    </div>
  {/if}
</Layout>
