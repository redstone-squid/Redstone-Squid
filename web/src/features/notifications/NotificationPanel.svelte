<script lang="ts">
  import CheckCheck from "@lucide/svelte/icons/check-check";
  import { onMount } from "svelte";
  import type { Attachment } from "svelte/attachments";
  import { ApiError, unwrap } from "@/api-client/api-error";
  import { BrowserApi, errorMessage } from "@/api-client/mutation";
  import { postInPlace } from "@/api-client/post-in-place";
  import { notificationInboxList } from "@/generated/sdk.gen";
  import type { InboxNotificationDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { settingRoute } from "@/navigation/accounts";
  import { notificationsRoute } from "@/navigation/notifications";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Skeleton from "@/ui/feedback/Skeleton.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import NotificationList from "./NotificationList.svelte";
  import { reportUnread } from "./presentation";
  import { onUnread } from "./unread";

  /**
   * The bell's panel: the newest notifications, marking them all read, and links to the inbox
   * and notification settings. On the server it renders only the links and, with `unread`,
   * Mark all as read, so it works without JavaScript. Hydrated, it loads the newest
   * notifications from the API each time its popover opens, and when Back restores the page.
   * Its forms post to the inbox and return to `returnTo`.
   */
  type Props = { unread: number; returnTo: string; apiBaseUrl: string };
  let { unread, returnTo, apiBaseUrl }: Props = $props();

  /** How many notifications the panel lists. */
  const RECENT = 6;
  const inbox = notificationsRoute.href();
  const api = $derived(new BrowserApi(apiBaseUrl));

  // `loaded.unread` is the count that came with the items; `count` follows changes since.
  let loaded = $state<{ items: InboxNotificationDetail[]; unread: number } | null>(null);
  let count = $state<number | null>(null);
  const unreadNow = $derived(count ?? loaded?.unread ?? unread);
  let failure = $state<string | null>(null);
  let markingAll = $state(false);
  let hydrated = $state(false);
  let pending: AbortController | undefined;

  async function load(): Promise<void> {
    pending?.abort();
    const request = new AbortController();
    pending = request;
    try {
      const page = unwrap(
        await notificationInboxList({
          client: api.client,
          query: { offset: 0, page_size: RECENT },
          signal: request.signal,
        }),
      );
      loaded = { items: page.items, unread: page.unread_count };
      count = null;
      failure = null;
      reportUnread(page.unread_count);
    } catch (caught) {
      if (!request.signal.aborted) failure = errorMessage(ApiError.from(caught));
    }
  }

  async function markAllRead(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    markingAll = true;
    try {
      await postInPlace(event.currentTarget as HTMLFormElement);
      await load();
    } catch (caught) {
      failure = (caught as Error).message;
    } finally {
      markingAll = false;
    }
  }

  onMount(() => {
    hydrated = true;
    return onUnread((change) => (count = change.count));
  });

  // The panel hydrates when its popover first opens, so load now, then on each later opening.
  const followPopover: Attachment<HTMLElement> = (element) => {
    const popover = element.closest<HTMLElement>("[popover]");
    const toggled = (event: ToggleEvent) => {
      if (event.newState === "open") void load();
      else pending?.abort();
    };
    // Back can restore this page from before a notification was opened or dismissed elsewhere.
    const shown = (event: PageTransitionEvent) => {
      if (event.persisted) void load();
    };
    if (popover?.matches(":popover-open") === true) void load();
    popover?.addEventListener("toggle", toggled);
    window.addEventListener("pageshow", shown);
    return () => {
      popover?.removeEventListener("toggle", toggled);
      window.removeEventListener("pageshow", shown);
    };
  };
</script>

<div {@attach followPopover}>
  <Layout pattern="stack" gap="xs">
    <Layout pattern="split" gap="xs">
      <Heading level={2} size="sm">{m.notificationsTitle()}</Heading>
      {#if unreadNow > 0}
        <form method="post" action={inbox} onsubmit={markAllRead}>
          <input type="hidden" name="intent" value="read-all" />
          <input type="hidden" name="return" value={returnTo} />
          <!-- Leave anything newer than the newest shown item unread. -->
          <input type="hidden" name="through_id" value={loaded?.items[0]?.id ?? ""} />
          <Button type="submit" variant="quiet" size="xs" icon={CheckCheck} pending={markingAll}>
            {m.notificationsMarkAllRead()}
          </Button>
        </form>
      {/if}
    </Layout>
    {#if failure !== null}
      <Text size="sm" tone="danger">{failure}</Text>
    {/if}
    {#if loaded !== null}
      <!-- A fresh list for each load, so changes made to the last one don't linger. -->
      {#key loaded}
        <NotificationList
          items={loaded.items}
          unread={loaded.unread}
          label={m.notificationsRecent()}
          empty={m.notificationsEmpty()}
          action={inbox}
          {returnTo}
          compact
          onemptied={load}
        />
      {/key}
    {:else if hydrated && failure === null}
      <div aria-busy="true" aria-label={m.notificationsRecent()}>
        <Skeleton shape="row" lines={2} />
      </div>
    {/if}
    <Layout pattern="split" gap="xs">
      <Link href={inbox} variant="standalone">{m.notificationsSeeAll()}</Link>
      <Link href={settingRoute({ section: "notifications" }).href()} variant="subtle">
        {m.notificationsSettings()}
      </Link>
    </Layout>
  </Layout>
</div>
