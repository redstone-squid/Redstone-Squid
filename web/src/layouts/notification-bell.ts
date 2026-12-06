// Load the newest notifications into the bell's panel each time it opens. The panel works
// without this: it still leads to the inbox.
const region = document.querySelector<HTMLElement>('[data-swap="notification-panel"]');
const panel = region?.closest<HTMLElement>("[popover]");
let pending: AbortController | undefined;

panel?.addEventListener("toggle", (event) => {
  pending?.abort();
  if (event.newState !== "open") return;
  const request = new AbortController();
  pending = request;
  const back = `${location.pathname}${location.search}`;
  void Promise.all([import("@/ui/lib/page-swap"), import("@/navigation/notifications")]).then(
    ([{ swapRegion }, { recentNotificationsRoute }]) =>
      swapRegion(
        recentNotificationsRoute.href({ query: { return: back } }),
        "notification-panel",
        request.signal,
      ),
    // A missing chunk leaves the panel's link to the inbox.
    () => undefined,
  );
});
