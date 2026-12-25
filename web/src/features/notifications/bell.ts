import { onUnread } from "./unread";

// Keep the bell's badge and name in step with the unread count that the inbox and the panel
// report as they change it.
onUnread(({ name, badge }) => {
  const panel = document.querySelector("[data-notification-panel]")?.closest("[popover]");
  const trigger = panel && document.querySelector(`[popovertarget="${panel.id}"]`);
  trigger?.setAttribute("aria-label", name);
  const bubble = trigger?.querySelector("[data-badge]");
  if (bubble) bubble.textContent = badge;
});
