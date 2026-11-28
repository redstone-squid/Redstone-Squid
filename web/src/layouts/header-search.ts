import type * as SearchDialog from "@/features/search/search-dialog";

// Runs on every page, so the dialog and Svelte load only when a visitor reaches for search.
const root = document.querySelector<HTMLElement>("[data-header-search]");
const triggers = root?.querySelectorAll("a") ?? [];
const searchPage = triggers[0]?.href;
const mac = /Mac|iPhone|iPad/.test(navigator.platform);
let dialog: Promise<typeof SearchDialog> | undefined;

function load(): Promise<typeof SearchDialog> {
  dialog ??= import("@/features/search/search-dialog").catch((error: unknown) => {
    dialog = undefined;
    throw error;
  });
  return dialog;
}

function open(fallback: string): void {
  load().then(
    ({ showSearchDialog }) => showSearchDialog(root?.dataset.headerSearch ?? ""),
    // Offline or after a deploy the chunk may be gone; the search page still works.
    () => location.assign(fallback),
  );
}

// A failed prefetch is retried when the visitor opens search.
const prefetch = (): void => void load().catch(() => undefined);

const hint = root?.querySelector("kbd");
if (hint) {
  hint.textContent = mac ? "⌘ K" : "Ctrl K";
  hint.hidden = false;
}
for (const trigger of triggers) {
  trigger.setAttribute("aria-keyshortcuts", mac ? "Meta+K" : "Control+K");
  trigger.addEventListener("pointerenter", prefetch, { once: true });
  trigger.addEventListener("focus", prefetch, { once: true });
  trigger.addEventListener("click", (event) => {
    // Modified clicks keep their browser meaning, such as opening the search page in a new tab.
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
      return;
    event.preventDefault();
    open(trigger.href);
  });
}

document.addEventListener("keydown", (event) => {
  if (
    searchPage === undefined ||
    event.defaultPrevented ||
    event.isComposing ||
    event.key.toLowerCase() !== "k" ||
    !(mac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey) ||
    event.shiftKey ||
    event.altKey ||
    // Rich text editors use the shortcut to insert a link. Plain fields have no use for it.
    (event.target instanceof HTMLElement &&
      (event.target.isContentEditable || event.target.closest("[role=textbox]") !== null))
  )
    return;
  event.preventDefault();
  open(searchPage);
});
