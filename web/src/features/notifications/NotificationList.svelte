<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import CircleDot from "@lucide/svelte/icons/circle-dot";
  import X from "@lucide/svelte/icons/x";
  import { onMount, tick } from "svelte";
  import type { Attachment } from "svelte/attachments";
  import { postInPlace } from "@/api-client/post-in-place";
  import type { InboxNotificationDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import { cn } from "@/ui/cn";
  import Link from "@/ui/content/Link.svelte";
  import { recordDetailRoute } from "@/navigation/records";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import { announce } from "@/ui/feedback/announcer";
  import { focusAfterRemoval } from "@/ui/lib/focus";
  import {
    notificationHref,
    notificationLook,
    notificationText,
    notificationTime,
    reportUnread,
  } from "./presentation";

  /**
   * Inbox rows, newest first, or `empty` when there are none. Opening an unread one marks it
   * read. Each row posts `read`, `unread` or `dismiss` with its `id` to `action`, the inbox,
   * and returns to `returnTo`. Hydrated, those apply in place, opening a row marks it read here
   * too, and each change reports the new count to the bell. `unread` counts the whole inbox
   * when `items` were loaded. Once every row is dismissed `onemptied` loads what follows them,
   * by default by reloading the page. `compact` is the bell's panel: tighter rows on no surface.
   */
  type Props = {
    items: InboxNotificationDetail[];
    label: string;
    empty: string;
    unread: number;
    action?: string;
    returnTo: string;
    compact?: boolean;
    onemptied?: () => void;
  };
  let {
    items,
    label,
    empty,
    unread,
    action,
    returnTo,
    compact = false,
    onemptied = () => location.reload(),
  }: Props = $props();

  type Change = { read?: boolean; dismissed?: boolean; pending?: boolean; error?: string };
  const changes = $state<Record<number, Change>>({});
  let hydrated = $state(false);
  onMount(() => (hydrated = true));

  let list: HTMLElement | undefined = $state();

  const isRead = (item: InboxNotificationDetail) => changes[item.id]?.read ?? item.read_at !== null;
  const shown = $derived(items.filter((item) => changes[item.id]?.dismissed !== true));
  const isUnreadNow = (item: InboxNotificationDetail) =>
    !isRead(item) && changes[item.id]?.dismissed !== true;
  const unreadNow = $derived(
    items.reduce(
      (count, item) => count + Number(isUnreadNow(item)) - Number(item.read_at === null),
      unread,
    ),
  );
  $effect(() => {
    if (hydrated) reportUnread(unreadNow);
  });

  async function submit(event: SubmitEvent, item: InboxNotificationDetail, next: Change) {
    if (!hydrated) return;
    event.preventDefault();
    const before = changes[item.id] ?? {};
    const index = shown.indexOf(item);
    // Read the form before the change replaces its fields or removes its row.
    const posted = postInPlace(event.currentTarget as HTMLFormElement);
    changes[item.id] = { ...before, ...next, pending: true, error: undefined };
    try {
      if (next.dismissed) {
        await tick();
        focusAfterRemoval(
          [...(list?.querySelectorAll<HTMLElement>("form:has([value=dismiss]) button") ?? [])],
          index,
          list,
        );
      }
      await posted;
      changes[item.id] = { ...changes[item.id], pending: false };
      announce(
        next.dismissed
          ? m.notificationsDismissed()
          : next.read
            ? m.notificationsMarkedRead()
            : m.notificationsMarkedUnread(),
      );
      if (shown.length === 0 && items.every(({ id }) => changes[id]?.pending !== true)) onemptied();
    } catch (caught) {
      const error = (caught as Error).message;
      changes[item.id] = { ...before, pending: false, error };
      announce(error);
    }
  }

  // A row changed here always links through the route that marks it read. Its link must not
  // change when a click marks it read, since the browser follows the link after the handler.
  const rowHref = (item: InboxNotificationDetail) =>
    notificationHref(changes[item.id]?.read === undefined ? item : { ...item, read_at: null });

  // Following an unread row's link marks it read on the server, even in another tab, so show it
  // read here at once. It also keeps the row read when Back restores this page from the cache.
  const trackOpens: Attachment<HTMLElement> = (element) => {
    const opened = (event: MouseEvent) => {
      if (event.button > 1) return;
      const href = (event.target as Element).closest("a[data-row-link]")?.getAttribute("href");
      const item = items.find((candidate) => !isRead(candidate) && rowHref(candidate) === href);
      if (item !== undefined) changes[item.id] = { ...changes[item.id], read: true };
    };
    element.addEventListener("click", opened);
    element.addEventListener("auxclick", opened);
    return () => {
      element.removeEventListener("click", opened);
      element.removeEventListener("auxclick", opened);
    };
  };
</script>

{#snippet rowAction(
  item: InboxNotificationDetail,
  value: "read" | "unread" | "dismiss",
  next: Change,
)}
  {@const { icon, name } = {
    read: { icon: Check, name: m.notificationsMarkRead() },
    unread: { icon: CircleDot, name: m.notificationsMarkUnread() },
    dismiss: { icon: X, name: m.notificationsDismiss() },
  }[value]}
  <form method="post" {action} onsubmit={(event) => submit(event, item, next)}>
    <input type="hidden" name="intent" {value} />
    <input type="hidden" name="id" value={item.id} />
    <input type="hidden" name="return" value={returnTo} />
    <IconButton
      type="submit"
      variant="quiet"
      size="xs"
      {icon}
      label={name}
      pending={changes[item.id]?.pending === true}
    />
  </form>
{/snippet}

<!-- Takes focus once the last row is dismissed. -->
<div bind:this={list} {@attach trackOpens}>
  {#if shown.length === 0}
    {#if compact}<Text size="sm" tone="muted">{empty}</Text>{:else}<EmptyState title={empty} />{/if}
  {:else}
    <List {label} surface={!compact}>
      {#each shown as item (item.id)}
        {@const text = notificationText(item)}
        {@const look = notificationLook(item)}
        {@const read = isRead(item)}
        {@const error = changes[item.id]?.error}
        <ListItem
          title={text.title}
          description={!compact &&
          item.payload.kind === "record_alias_changed" &&
          item.payload.records.length > 1
            ? undefined
            : text.description}
          href={rowHref(item)}
          unread={!read}
          unreadLabel={m.notificationsUnread()}
          density={compact ? "compact" : "comfortable"}
        >
          {#snippet leading()}<span
              class={cn(
                "flex items-center justify-center rounded-full",
                compact ? "size-8" : "size-9",
                look.tone,
              )}><look.icon class="size-4" aria-hidden="true" /></span
            >{/snippet}
          {#snippet meta()}<Timestamp {...notificationTime(item)} />{/snippet}
          {#snippet trailing()}
            <!-- One form for both, so the button keeps focus when a press turns it around. -->
            {@render rowAction(item, read ? "unread" : "read", { read: !read })}
            {@render rowAction(item, "dismiss", { dismissed: true })}
          {/snippet}
          {#if !compact && item.payload.kind === "record_alias_changed" && item.payload.records.length > 1}
            {@const move = item.payload.transition}
            <ul>
              {#each item.payload.records as record (record.id)}
                <li>
                  <Link
                    href={recordDetailRoute(move.edition, record.id).href({
                      query: { version: move.current },
                    })}>{record.catalogue_name?.inline ?? record.historical_label}</Link
                  >
                </li>
              {/each}
            </ul>
          {/if}
          {#if error}<Text size="sm" tone="danger" as="span">{error}</Text>{/if}
        </ListItem>
      {/each}
    </List>
  {/if}
</div>
