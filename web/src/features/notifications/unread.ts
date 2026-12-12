/**
 * The inbox's unread count as it changes in the browser, so the header's bell can follow
 * what the inbox and its panel do in place. The event carries the bell's new name and badge,
 * so the script that updates it, which every page loads, needs no message catalog.
 */
export const UNREAD_EVENT = "notifications-unread";
export type UnreadChange = { count: number; name: string; badge: string };

/** Call `listener` with each change. Returns a function that stops listening. */
export function onUnread(listener: (change: UnreadChange) => void): () => void {
  const handle = (event: Event) => listener((event as CustomEvent<UnreadChange>).detail);
  window.addEventListener(UNREAD_EVENT, handle);
  return () => window.removeEventListener(UNREAD_EVENT, handle);
}
