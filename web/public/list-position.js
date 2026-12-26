/* global document, history, location, sessionStorage */
// Before the first paint, take the place in a listing that the link to this page left, and make
// room for the controls. src/features/catalogue/list-position.ts leaves it and fills them in.
try {
  const opening = JSON.parse(sessionStorage.getItem("list") ?? "null");
  sessionStorage.removeItem("list");
  if (opening?.path === location.pathname)
    history.replaceState({ ...history.state, place: opening.place }, "");
  if (history.state?.place) document.documentElement.dataset.listed = "";
} catch {
  // Storage can be blocked, and then no link left a place either.
}
