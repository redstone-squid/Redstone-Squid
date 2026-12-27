<script lang="ts">
  import ListPlus from "@lucide/svelte/icons/list-plus";
  import { createQuery } from "@tanstack/svelte-query";
  import { onMount, tick } from "svelte";
  import { ApiError, unwrap } from "@/api-client/api-error";
  import { BrowserApi, errorMessage } from "@/api-client/mutation";
  import {
    collectionsCreate,
    collectionsEntriesAdd,
    collectionsEntriesRemove,
    collectionsList,
  } from "@/generated/sdk.gen";
  import type { CatalogueTarget, CollectionSummary, CreatorTarget } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Skeleton from "@/ui/feedback/Skeleton.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { isPlainClick } from "@/ui/lib/navigation";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import Dialog from "@/ui/overlays/Dialog.svelte";
  import { collectionVisibilityLabel } from "./visibility";

  /**
   * "Add to collection…": a dialog listing the visitor's collections, each checked when it holds
   * `target`. Checking adds the item and unchecking removes it at once; naming a new collection
   * creates it with the item in it. Until it hydrates, and for anonymous visitors, the button
   * links to `fallbackHref`, the page doing the same with a form.
   */
  type Props = {
    target: CatalogueTarget | CreatorTarget;
    fallbackHref: string;
    apiBaseUrl: string;
    signedIn: boolean;
    /** Enhance the existing More menu link instead of rendering a trigger. */
    menuLink?: boolean;
  };
  let { target, fallbackHref, apiBaseUrl, signedIn, menuLink = false }: Props = $props();

  const api = $derived(new BrowserApi(apiBaseUrl));
  let open = $state(false);
  let menuTrigger: HTMLElement | null = null;
  onMount(() => {
    if (!signedIn || !menuLink) return;
    const link = document.querySelector<HTMLAnchorElement>(
      `[popover] a[href="${CSS.escape(fallbackHref)}"]`,
    );
    const menu = link?.closest<HTMLElement>("[popover]");
    if (!link || !menu) return;
    menuTrigger = document.querySelector<HTMLButtonElement>(
      `button[popovertarget="${CSS.escape(menu.id)}"]`,
    );
    function show(event: MouseEvent) {
      if (!isPlainClick(event)) return;
      event.preventDefault();
      menu?.hidePopover();
      open = true;
    }
    link.addEventListener("click", show);
    return () => link.removeEventListener("click", show);
  });

  let failure = $state<string | null>(null);
  let pending = $state(false);
  let title = $state("");
  const queryKey = $derived(["collections", "membership", target.kind, target.id]);
  const filter = $derived(
    target.kind === "creator" ? { creator_id: target.id } : { [`${target.kind}_id`]: target.id },
  );

  // An account has at most 200 collections, so the dialog reads every page.
  const collections = createQuery(
    () => ({
      queryKey,
      queryFn: async ({ signal }) => {
        const items: CollectionSummary[] = [];
        let cursor: string | undefined;
        do {
          const page = unwrap(
            await collectionsList({
              client: api.client,
              query: { ...filter, cursor, page_size: 50 },
              signal,
            }),
          );
          items.push(...page.items);
          cursor = page.next?.cursor ?? undefined;
        } while (cursor !== undefined);
        return items;
      },
      enabled: open,
    }),
    () => pageQueryClient(),
  );
  const items = $derived(collections.data ?? []);
  const holding = $derived(items.filter((item) => item.entry_id !== null).map((item) => item.id));
  // Follows the visitor's clicks until the collections load again.
  let checked = $derived(holding);

  async function write(send: () => Promise<unknown>) {
    const pressed = document.activeElement;
    pending = true;
    failure = null;
    try {
      await send();
    } catch (caught) {
      failure = errorMessage(ApiError.from(caught));
    }
    // The next change is worked out from the stored collections, so wait until they are current.
    await pageQueryClient().invalidateQueries({ queryKey });
    checked = holding;
    pending = false;
    // Disabling the form dropped focus. Return it unless the visitor has moved on.
    await tick();
    if (document.activeElement === document.body && pressed instanceof HTMLElement) pressed.focus();
  }

  function toggle(value: string | string[]) {
    const now = new Set(Array.isArray(value) ? value : [value]);
    const changed = items.find((item) => now.has(item.id) !== (item.entry_id !== null));
    if (changed === undefined) return;
    const path = { collection_id: changed.id };
    const options = { idempotencyKey: crypto.randomUUID() };
    void write(() =>
      changed.entry_id === null
        ? api.mutate(
            (headers) =>
              collectionsEntriesAdd({ client: api.client, headers, path, body: { target } }),
            options,
          )
        : api.mutate(
            (headers) =>
              collectionsEntriesRemove({
                client: api.client,
                headers,
                path: { ...path, entry_id: changed.entry_id ?? "" },
              }),
            options,
          ),
    );
  }

  function create(event: SubmitEvent) {
    event.preventDefault();
    const name = title.trim();
    if (name === "") return;
    void write(async () => {
      await api.mutate(
        (headers) =>
          collectionsCreate({
            client: api.client,
            headers,
            body: { title: name, visibility: "private", first_entry: { target } },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
      title = "";
    });
  }
</script>

{#if signedIn}
  <Dialog
    bind:open
    size="lg"
    title={m.collectionsAdd()}
    closeLabel={m.collectionsClose()}
    trigger={menuLink ? undefined : { label: m.collectionsAddAction(), icon: ListPlus }}
    returnFocus={() => menuTrigger}
    {fallbackHref}
  >
    <Layout pattern="stack" gap="lg">
      {#if failure}<Notice tone="danger" role="alert">{failure}</Notice>{/if}
      {#if collections.isPending}
        <Skeleton shape="row" lines={3} />
      {:else if collections.isError}
        <Notice tone="danger" role="alert">{errorMessage(ApiError.from(collections.error))}</Notice>
      {:else}
        <form onsubmit={create}>
          <ChoiceGroup
            type="checkbox"
            name="collection"
            label={m.collectionsTitle()}
            labelVisibility="hidden"
            bind:value={() => checked, (next) => (checked = [next].flat())}
            disabled={pending}
            onchange={toggle}
            options={items.map((item) => ({
              value: item.id,
              label: item.title,
              description: `${m.collectionEntryCount({ count: item.entry_count })} · ${collectionVisibilityLabel(item.visibility)}`,
            }))}
            search={{ label: m.collectionsFilter(), empty: m.collectionsFilterEmpty() }}
            add={{
              label: m.collectionsNew(),
              name: "title",
              maxlength: 160,
              submit: m.collectionsCreateShort(),
            }}
            bind:addValue={title}
          />
        </form>
      {/if}
    </Layout>
  </Dialog>
{:else if !menuLink}
  <Button href={fallbackHref} icon={ListPlus}>{m.collectionsAddAction()}</Button>
{/if}
