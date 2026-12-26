import { floatingPanelClass } from "@/ui/overlays/styles";

/**
 * Keyboard shortcuts for whatever the page already shows.
 *
 * An element marked `data-hotkey` is clicked by that key, so its label, permissions and effect
 * stay in one place. `data-hotkey-focus` only moves focus to the element's first control, for
 * decisions a stray key must not make. The first usable element wins when several share a key;
 * `data-hotkey-label` names one whose own text doesn't. `g` followed by a destination's key
 * goes there, and `j` and `k` move through the items of a `data-list` region. None of them work
 * while focus is inside `data-own-keys`, for widgets that use letters themselves.
 */

/** The main link of each item in a listing: a `Card`, a `ListItem` or a table row. */
export const ITEM_LINKS = "[data-card-link], [data-row-link]";

export type Destination = { label: string; href: string; key?: string };
export type PageAction = { key: string; label: string; run: () => void };

const TEXT_ENTRY =
  "input:not([type=checkbox], [type=radio], [type=button], [type=submit]), textarea, select, [contenteditable]:not([contenteditable=false]), [role=textbox], [role=combobox]";
/** Things that sit above the page and have their own keys. */
const OVERLAYS =
  "dialog[open], [role=dialog]:not([popover]), [role=alertdialog], [role=menu], [popover=auto]:popover-open, [popover=manual]:focus-within, .pswp";
const HINT_DELAY = 500;

const isVisible = (element: Element) => element.checkVisibility();

/** The character `event` types as a shortcut, or null when it belongs to something else. */
function shortcutKey(event: KeyboardEvent): string | null {
  // AltGr reports Ctrl and Alt on Windows, and some layouts need it for brackets.
  const modified = (event.ctrlKey || event.altKey) && !event.getModifierState("AltGraph");
  if (event.defaultPrevented || event.isComposing || modified || event.metaKey) return null;
  if (
    event.target instanceof Element &&
    event.target.closest(`${TEXT_ENTRY}, [data-own-keys]`) !== null
  )
    return null;
  if ([...document.querySelectorAll(OVERLAYS)].some(isVisible)) return null;
  // Layouts without Latin letters, such as Russian, use the key's position.
  const key = /^[\x21-\x7E]$/.test(event.key) ? event.key : /^Key([A-Z])$/.exec(event.code)?.[1];
  return key?.toLowerCase() ?? null;
}

/** What the page's marked elements do, in page order. Items of a closed menu count. */
export function pageActions(): PageAction[] {
  const actions = new Map<string, PageAction>();
  for (const element of document.querySelectorAll<HTMLElement>(
    "[data-hotkey], [data-hotkey-focus]",
  )) {
    const { hotkey, hotkeyFocus, hotkeyLabel } = element.dataset;
    const key = hotkey ?? hotkeyFocus ?? "";
    if (actions.has(key) || element.matches(":disabled, [aria-disabled=true]")) continue;
    if (!isVisible(element) && element.closest("[popover]") === null) continue;
    actions.set(key, {
      key,
      label: hotkeyLabel ?? element.ariaLabel ?? element.textContent.trim(),
      run: () => {
        if (hotkey !== undefined) element.click();
        else element.querySelector<HTMLElement>("button:enabled, summary")?.focus();
      },
    });
  }
  return actions.values().toArray();
}

/** Focus the next or previous item, starting from the first one on screen. */
function moveThroughList(step: 1 | -1): boolean {
  const links = [
    ...document.querySelectorAll<HTMLAnchorElement>(`[data-list] :is(${ITEM_LINKS})`),
  ].filter(isVisible);
  const current = links.findIndex((link) => link === document.activeElement);
  // Several cards in a row can show one item, such as a shared record.
  const next =
    current === -1
      ? (links.find((link) => link.getBoundingClientRect().top >= 0) ?? links.at(-1))
      : (step === 1 ? links.slice(current + 1) : links.slice(0, current).toReversed()).find(
          (link) => link.href !== links[current]?.href,
        );
  if (next !== undefined) {
    next.focus({ preventScroll: true });
    (next.closest("li, tr, article") ?? next).scrollIntoView({ block: "nearest" });
  }
  return links.length > 0;
}

/** Leave `field` for the element focused before it, so single-letter shortcuts work again. */
export function returnFocus(field: HTMLElement, from: Element | null): void {
  field.blur();
  if (from instanceof HTMLElement && from !== document.body) from.focus({ preventScroll: true });
}

/** Focus the page's own search field. Escape goes back to where the visitor was. */
function focusSearch(): boolean {
  const field = [
    ...document.querySelectorAll<HTMLInputElement>("main input[type=search]:enabled"),
  ].find(isVisible);
  if (field === undefined) return false;
  const from = document.activeElement;
  field.focus();
  if (document.activeElement !== field) return false;
  field.select();
  // On the window, so that a list of suggestions can close first.
  const leave = (event: KeyboardEvent) => {
    if (event.key !== "Escape" || event.isComposing || event.defaultPrevented) return;
    // Browsers that clear a search field on Escape would drop the listing's search.
    event.preventDefault();
    returnFocus(field, from);
  };
  const controller = new AbortController();
  const { signal } = controller;
  window.addEventListener("keydown", leave, { signal });
  field.addEventListener("blur", () => controller.abort(), { signal });
  // Removing a focused field doesn't fire blur in every browser.
  document.addEventListener(
    "astro:after-swap",
    () => {
      if (!field.isConnected) controller.abort();
    },
    { signal },
  );
  return true;
}

/** List where each letter after `g` goes. Screen readers get the same list from the help dialog. */
function showHints(destinations: Destination[]): HTMLElement {
  const panel = document.createElement("div");
  panel.popover = "manual";
  panel.ariaHidden = "true";
  panel.className = `${floatingPanelClass} inset-x-0 top-auto bottom-4 mx-auto w-fit p-4`;
  const list = document.createElement("ul");
  list.className = "grid grid-cols-2 gap-x-6 gap-y-2";
  for (const { key, label } of destinations) {
    if (key === undefined) continue;
    const item = document.createElement("li");
    item.className = "flex items-center gap-2";
    const letter = document.createElement("kbd");
    letter.className =
      "rounded-xs border border-line-strong bg-surface px-1.5 py-0.5 font-mono text-xs";
    letter.textContent = key;
    item.append(letter, label);
    list.append(item);
  }
  panel.append(list);
  document.body.append(panel);
  panel.showPopover();
  return panel;
}

/** Listen for shortcuts. `openSearch` runs for `/` on a page without a search field of its own. */
export function startHotkeys(destinations: Destination[], openSearch: () => void): void {
  let going = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let hints: HTMLElement | undefined;
  function stopGoing(): void {
    going = false;
    clearTimeout(timer);
    hints?.remove();
    hints = undefined;
  }

  function run(key: string): boolean {
    if (key === "g") {
      going = true;
      timer = setTimeout(() => {
        hints = showHints(destinations);
      }, HINT_DELAY);
      return true;
    }
    if (key === "j") return moveThroughList(1);
    if (key === "k") return moveThroughList(-1);
    if (key === "/") {
      if (!focusSearch()) openSearch();
      return true;
    }
    const action = pageActions().find((candidate) => candidate.key === key);
    action?.run();
    return action !== undefined;
  }

  document.addEventListener("keydown", (event) => {
    if (["Shift", "Control", "Alt", "AltGraph", "Meta"].includes(event.key)) return;
    const wasGoing = going;
    stopGoing();
    const key = shortcutKey(event);
    if (key === null || (event.repeat && key !== "j" && key !== "k")) return;
    if (wasGoing) {
      // Any key ends the jump, so a mistyped one can't also act on the page.
      event.preventDefault();
      const destination = destinations.find((candidate) => candidate.key === key);
      if (destination !== undefined) location.assign(destination.href);
    } else if (run(key)) event.preventDefault();
  });
  document.addEventListener("pointerdown", stopGoing);
  window.addEventListener("blur", stopGoing);
  window.addEventListener("pagehide", stopGoing);
}
