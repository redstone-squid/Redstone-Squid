/* global document, location, sessionStorage */
// Before the first paint, make room for the controls of the listing this page was opened from.
// src/features/catalogue/list-position.ts saves the listing and fills the controls in.
try {
  const list = JSON.parse(sessionStorage.getItem("list") ?? "null");
  if (list?.items.some((item) => item.split("?")[0] === location.pathname)) {
    document.documentElement.dataset.listed = "";
  }
} catch {
  // Storage can be blocked, and then no listing was saved either.
}
