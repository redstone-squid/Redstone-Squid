<script lang="ts">
  import type { InboxNotificationDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import { notificationHref, notificationText, notificationTime } from "./presentation";

  /**
   * Inbox rows, newest first. Following an unread one marks it read.
   * `compact` is the bell's panel: tighter rows on no surface of their own, and no per-row
   * forms. Otherwise each row posts `read` or `unread` with its `id` to the current page.
   */
  type Props = { items: InboxNotificationDetail[]; label: string; compact?: boolean };
  let { items, label, compact = false }: Props = $props();
</script>

<List {label} surface={!compact}>
  {#each items as item (item.id)}
    {@const text = notificationText(item)}
    {@const unread = item.read_at === null}
    {#snippet actions()}
      <form method="post">
        <input type="hidden" name="id" value={item.id} />
        <Button
          type="submit"
          name="action"
          value={unread ? "read" : "unread"}
          variant="quiet"
          size="sm"
        >
          {unread ? m.notificationsMarkRead() : m.notificationsMarkUnread()}
        </Button>
      </form>
    {/snippet}
    <ListItem
      title={text.title}
      description={text.description}
      href={notificationHref(item)}
      {unread}
      unreadLabel={m.notificationsUnread()}
      density={compact ? "compact" : "comfortable"}
      trailing={compact ? undefined : actions}
    >
      {#snippet meta()}<Timestamp {...notificationTime(item)} />{/snippet}
    </ListItem>
  {/each}
</List>
