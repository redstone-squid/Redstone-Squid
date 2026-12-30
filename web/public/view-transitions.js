/* global URL, addEventListener, document, location, window */
function setPaginationDirection(transition, activation) {
  const from = new URL(activation.from.url);
  const to = new URL(activation.entry.url);
  const delta =
    Number(to.searchParams.get("page") ?? 1) - Number(from.searchParams.get("page") ?? 1);
  for (const url of [from, to]) {
    url.searchParams.delete("page");
    url.searchParams.sort();
  }
  if (from.pathname === to.pathname && from.search === to.search && delta) {
    transition.types?.add(delta > 0 ? "page-forward" : "page-back");
  }
}

/*
 * Morph a clicked card or row into the page it opens, and back again. The page earlier in history
 * names only the item linking to the other, and the later one only its own heading and media, so
 * no name repeats and unrelated pages only cross-fade.
 */
function nameMorph(transition, otherUrl, earlier) {
  const { pathname } = new URL(otherUrl);
  if (pathname === location.pathname) return;
  let title, media;
  if (earlier) {
    const link = [...document.querySelectorAll("a[data-card-link], a[data-row-link]")].find(
      (candidate) => candidate.pathname === pathname,
    );
    // The link wraps across lines, which cannot be captured, so name the block around it.
    title = link?.parentElement;
    media = link?.closest("[data-morph-item]")?.querySelector("[data-morph-media] img");
  } else {
    title = document.querySelector("[data-morph-title]");
    media = document.querySelector("[data-morph-media] img");
  }
  const named = Object.entries({ "morph-title": title, "morph-media": media }).filter(
    ([, element]) => {
      if (!element) return false;
      // An element scrolled out of view would fly in from off screen.
      const { top, bottom } = element.getBoundingClientRect();
      return bottom > 0 && top < window.innerHeight;
    },
  );
  for (const [name, element] of named) element.style.viewTransitionName = name;
  // A page restored from the back/forward cache must not keep the names.
  const forget = () => {
    for (const [, element] of named) element.style.viewTransitionName = "";
  };
  transition.finished.then(forget, forget);
}

function prepare(transition, activation, leaving) {
  if (!transition || !activation?.from?.url || !activation.entry?.url) return;
  setPaginationDirection(transition, activation);
  const { from, entry, navigationType } = activation;
  const back = navigationType === "traverse" && entry.index < from.index;
  nameMorph(transition, leaving ? entry.url : from.url, leaving !== back);
}
addEventListener("pageswap", (event) => prepare(event.viewTransition, event.activation, true));
addEventListener("pagereveal", (event) =>
  prepare(event.viewTransition, window.navigation?.activation, false),
);
