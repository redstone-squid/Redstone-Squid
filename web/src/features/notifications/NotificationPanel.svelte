<script lang="ts">
  import type { InboxNotificationDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { notificationsRoute } from "@/navigation/notifications";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import NotificationList from "./NotificationList.svelte";

  /**
   * The bell's panel: the newest notifications, marking them all read, and a link to the
   * inbox. `items` is null until a script loads them; the header renders it that way on
   * every page, so without JavaScript the panel still leads to the inbox. Marking all read
   * returns to `returnTo` and leaves anything newer than the newest shown item unread.
   */
  type Props = { items: InboxNotificationDetail[] | null; unread: number; returnTo: string };
  let { items, unread, returnTo }: Props = $props();
  const inbox = notificationsRoute.href();
  const throughId = $derived(items?.[0]?.id);
</script>

<Layout pattern="stack" gap="xs">
  <Layout pattern="split" gap="xs">
    <Heading level={2} size="sm">{m.notificationsTitle()}</Heading>
    {#if unread > 0}
      <form method="post" action={inbox}>
        <input type="hidden" name="return" value={returnTo} />
        <input type="hidden" name="through_id" value={throughId ?? ""} />
        <Button type="submit" name="action" value="read-all" variant="quiet" size="sm">
          {m.notificationsMarkAllRead()}
        </Button>
      </form>
    {/if}
  </Layout>
  {#if items !== null && items.length > 0}
    <NotificationList {items} label={m.notificationsRecent()} compact />
  {:else if items !== null}
    <Text size="sm" tone="muted">{m.notificationsEmpty()}</Text>
  {/if}
  <Link href={inbox} variant="standalone">{m.notificationsSeeAll()}</Link>
</Layout>
