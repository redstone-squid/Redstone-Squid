import { onUnread } from "./unread";

// Load the newest notifications into the bell's panel each time it opens, apply its forms in
// place, and keep the badge current. The panel works without this: it still leads to the inbox,
// and its forms post there and come back.
const NAME = "notification-panel";
const region = document.querySelector<HTMLElement>(`[data-swap="${NAME}"]`);
const panel = region?.closest<HTMLElement>("[popover]");
const trigger = panel && document.querySelector<HTMLElement>(`[popovertarget="${panel.id}"]`);
let pending: AbortController | undefined;

async function showUnread(count: number): Promise<void> {
  const [m, { unreadBadge }] = await Promise.all([
    import("@/locales/messages.gen"),
    import("./presentation"),
  ]);
  trigger?.setAttribute("aria-label", m.notificationsBell({ count }));
  const badge = trigger?.querySelector("[data-badge]");
  if (badge) badge.textContent = unreadBadge(count) ?? "";
}

async function refresh(): Promise<void> {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  const back = `${location.pathname}${location.search}`;
  const [{ swapRegion }, { recentNotificationsRoute }] = await Promise.all([
    import("@/ui/lib/page-swap"),
    import("@/navigation/notifications"),
  ]);
  const swapped = await swapRegion(
    recentNotificationsRoute.href({ query: { return: back } }),
    NAME,
    request.signal,
  );
  if (swapped?.dataset.unread !== undefined) await showUnread(Number(swapped.dataset.unread));
}

// A missing chunk leaves the panel as the server rendered it.
const quietly = (work: Promise<void>) => void work.catch(() => undefined);

panel?.addEventListener("toggle", (event) => {
  if (event.newState === "open") quietly(refresh());
  else pending?.abort();
});

panel?.addEventListener("submit", (event) => {
  const form = event.target as HTMLFormElement;
  event.preventDefault();
  quietly(
    import("@/api-client/post-in-place")
      .then(({ postInPlace }) => postInPlace(form))
      .then(refresh, () => {
        // Post it normally, so the inbox shows why it failed.
        HTMLFormElement.prototype.submit.call(form);
      }),
  );
});

// Back can restore a page from before a notification was opened or dismissed elsewhere.
window.addEventListener("pageshow", (event) => {
  if (event.persisted && panel instanceof HTMLElement) quietly(refresh());
});

onUnread((count) => quietly(showUnread(count)));
