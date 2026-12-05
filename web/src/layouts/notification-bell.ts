// Load the newest notifications into the bell's panel each time it opens. The panel works
// without this: it still leads to the inbox.
const region = document.querySelector<HTMLElement>('[data-swap="notification-panel"]');
const source = region?.dataset.src;
const panel = region?.closest<HTMLElement>("[popover]");
let pending: AbortController | undefined;

panel?.addEventListener("toggle", (event) => {
  pending?.abort();
  if (event.newState !== "open" || source === undefined) return;
  const request = new AbortController();
  pending = request;
  const back = encodeURIComponent(`${location.pathname}${location.search}`);
  void import("@/ui/lib/page-swap").then(
    ({ swapRegion }) =>
      swapRegion(`${source}?return=${back}`, "notification-panel", request.signal),
    // A missing chunk leaves the panel's link to the inbox.
    () => undefined,
  );
});
