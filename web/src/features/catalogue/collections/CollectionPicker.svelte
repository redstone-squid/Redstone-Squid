<script lang="ts">
  import ListPlus from "@lucide/svelte/icons/list-plus";
  import { createQuery } from "@tanstack/svelte-query";
  import { tick } from "svelte";
  import { collectionsFor, membershipChanges } from "@/api-client/collections";
  import { ApiError } from "@/api-client/api-error";
  import { BrowserApi, errorMessage } from "@/api-client/mutation";
  import { collectionsMemberships } from "@/generated/sdk.gen";
  import type { CatalogueTarget, CreatorTarget, MembershipChange } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Skeleton from "@/ui/feedback/Skeleton.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { leaveMenu } from "@/ui/lib/menu";
  import { isPlainClick } from "@/ui/lib/navigation";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import Dialog from "@/ui/overlays/Dialog.svelte";
  import { collectionChoices } from "./presentation";

  /**
   * "Add to collection…": a dialog listing the visitor's collections, each checked when it holds
   * `target`. Checking adds the item and unchecking removes it at once; naming a new collection
   * creates it with the item in it. Until it hydrates, the button links to `fallbackHref`, the
   * page doing the same with a form.
   */
  type Props = {
    target: CatalogueTarget | CreatorTarget;
    fallbackHref: string;
    apiBaseUrl: string;
    /** Open from the More menu's link to `fallbackHref` instead of rendering a trigger. */
    menuLink?: boolean;
  };
  let { target, fallbackHref, apiBaseUrl, menuLink = false }: Props = $props();

  const api = $derived(new BrowserApi(apiBaseUrl));
  let open = $state(false);
  let menuTrigger: HTMLElement | null = null;

  function openFromMenu(event: MouseEvent) {
    if (!menuLink || !isPlainClick(event)) return;
    const link = event.target.closest<HTMLAnchorElement>("[popover] a[href]");
    if (link?.getAttribute("href") !== fallbackHref) return;
    event.preventDefault();
    menuTrigger = leaveMenu(link);
    open = true;
  }

  let failure = $state<string | null>(null);
  let pending = $state(false);
  let title = $state("");
  const queryKey = $derived(["collections", "membership", target.kind, target.id]);

  const collections = createQuery(
    () => ({
      queryKey,
      queryFn: ({ signal }) => collectionsFor(api.client, target, { signal }),
      enabled: open,
    }),
    () => pageQueryClient(),
  );
  const items = $derived(collections.data ?? []);
  const choices = $derived(collectionChoices(items, m.collectionsCreateShort()));
  // Follows the visitor's clicks until the collections load again.
  let checked = $derived(choices.value);

  async function write(changes: MembershipChange[], new_title?: string) {
    if (pending) return;
    const pressed = document.activeElement;
    pending = true;
    failure = null;
    try {
      await api.mutate(
        (headers) =>
          collectionsMemberships({
            client: api.client,
            headers,
            body: { target, changes, new_title },
          }),
        { idempotencyKey: crypto.randomUUID() },
      );
      if (new_title !== undefined) title = "";
    } catch (caught) {
      failure = errorMessage(ApiError.from(caught));
    }
    // The next change is worked out from the stored collections, so wait until they are current.
    await pageQueryClient().invalidateQueries({ queryKey });
    checked = choices.value;
    pending = false;
    // Disabling the form dropped focus. Return it unless the visitor has moved on.
    await tick();
    if (document.activeElement === document.body && pressed instanceof HTMLElement) pressed.focus();
  }

  function toggle(value: string | string[]) {
    const now = new Set(Array.isArray(value) ? value : [value]);
    const changes = membershipChanges(items, now);
    if (changes.length > 0) void write(changes);
  }

  function create(event: SubmitEvent) {
    event.preventDefault();
    const name = title.trim();
    if (name !== "") void write([], name);
  }
</script>

<svelte:document onclick={openFromMenu} />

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
          {...choices}
          bind:value={() => checked, (next) => (checked = [next].flat())}
          disabled={pending}
          onchange={toggle}
          bind:addValue={title}
        />
      </form>
    {/if}
  </Layout>
</Dialog>
