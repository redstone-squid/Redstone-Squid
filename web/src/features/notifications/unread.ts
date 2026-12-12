/**
 * The inbox's unread count as it changes in the browser, so the header's bell can follow
 * what the inbox page does in place.
 */
const UNREAD_EVENT = "notifications-unread";

export function reportUnread(count: number): void {
  window.dispatchEvent(new CustomEvent<number>(UNREAD_EVENT, { detail: count }));
}

export function onUnread(listener: (count: number) => void): void {
  window.addEventListener(UNREAD_EVENT, (event) => listener((event as CustomEvent<number>).detail));
}
