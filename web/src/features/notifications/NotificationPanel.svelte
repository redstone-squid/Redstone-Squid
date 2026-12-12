<script lang="ts">
  import CheckCheck from "@lucide/svelte/icons/check-check";
  import type { InboxNotificationDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { settingRoute } from "@/navigation/accounts";
  import { notificationsRoute } from "@/navigation/notifications";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import NotificationList from "./NotificationList.svelte";

  /**
   * The bell's panel: the newest notifications, marking them all read, and links to the inbox
   * and notification settings. `items` is null until a script loads them; the header renders
   * it that way on every page, so without JavaScript the panel still leads to the inbox. Its
   * forms return to `returnTo`, and marking all read leaves anything newer than the newest
   * shown item unread.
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
        <input type="hidden" name="intent" value="read-all" />
        <input type="hidden" name="return" value={returnTo} />
        <input type="hidden" name="through_id" value={throughId ?? ""} />
        <Button type="submit" variant="quiet" size="xs" icon={CheckCheck}>
          {m.notificationsMarkAllRead()}
        </Button>
      </form>
    {/if}
  </Layout>
  {#if items !== null}
    <NotificationList
      {items}
      {unread}
      label={m.notificationsRecent()}
      empty={m.notificationsEmpty()}
      action={inbox}
      {returnTo}
      compact
    />
  {/if}
  <Layout pattern="split" gap="xs">
    <Link href={inbox} variant="standalone">{m.notificationsSeeAll()}</Link>
    <Link href={settingRoute({ section: "notifications" }).href()} variant="subtle">
      {m.notificationsSettings()}
    </Link>
  </Layout>
</Layout>
