/**
 * Tooltips: the name of a control that shows only an icon, once the pointer rests on it or
 * keyboard focus reaches it. The control opts in with `data-tooltip="name"`, so buttons on static
 * pages need no hydration; `IconButton` does this itself.
 *
 * The control must have the same accessible name. The tooltip only repeats it, so it stays out of
 * the accessibility tree. Touch never opens one.
 */

const OPEN_DELAY = 400;
// Long enough for the pointer to cross from the control to the tooltip.
const CLOSE_DELAY = 120;
const GAP = 6;

let tip: HTMLElement | undefined;
// Kept after a click or Escape hides the tooltip, so it stays hidden until the visitor returns.
let trigger: HTMLElement | undefined;
let timer: number | undefined;

const triggerAt = (target: EventTarget | null) =>
  target instanceof Element
    ? (target.closest<HTMLElement>("[data-tooltip]") ?? undefined)
    : undefined;

function schedule(action: () => void, delay: number): void {
  window.clearTimeout(timer);
  timer = window.setTimeout(action, delay);
}

function hide(): void {
  window.clearTimeout(timer);
  tip?.remove();
}

function enter(next: HTMLElement): void {
  if (next === trigger) return;
  trigger = next;
  // Moving along a row of icons needs no second wait.
  schedule(show, tip?.isConnected === true ? 0 : OPEN_DELAY);
}

function leave(): void {
  trigger = undefined;
  schedule(hide, CLOSE_DELAY);
}

function createTip(): HTMLElement {
  const element = document.createElement("div");
  element.popover = "hint";
  element.ariaHidden = "true";
  element.className =
    "fixed inset-auto m-0 w-max max-w-xs rounded-xs border border-transparent bg-fg px-2 py-1 text-xs font-normal text-surface shadow-overlay motion-safe:transition-opacity motion-safe:duration-fast motion-safe:starting:opacity-0";
  return element;
}

function show(): void {
  const name = trigger?.dataset.tooltip;
  if (trigger?.isConnected !== true || name === undefined) return;
  tip ??= createTip();
  tip.textContent = name;
  // Inside an open dialog or popover, so that using the tooltip does not count as leaving it.
  (trigger.closest("[role=dialog], [popover]") ?? document.body).append(tip);
  tip.showPopover();
  const anchor = trigger.getBoundingClientRect();
  const left = anchor.left + (anchor.width - tip.offsetWidth) / 2;
  const above = anchor.top - GAP - tip.offsetHeight;
  const maxLeft = document.documentElement.clientWidth - tip.offsetWidth;
  tip.style.left = `${Math.max(0, Math.min(left, maxLeft))}px`;
  tip.style.top = `${above >= 0 ? above : anchor.bottom + GAP}px`;
}

if ("showPopover" in HTMLElement.prototype) {
  document.addEventListener("pointerover", ({ target, pointerType }) => {
    if (pointerType === "touch") return;
    if (target instanceof Node && tip?.contains(target) === true) {
      window.clearTimeout(timer);
      return;
    }
    const next = triggerAt(target);
    if (next !== undefined) enter(next);
    // Moving the pointer elsewhere must not close a tooltip that keyboard focus opened.
    else if (trigger?.matches(":focus-visible") !== true) leave();
  });
  document.documentElement.addEventListener("pointerleave", leave);
  document.addEventListener("focusin", ({ target }) => {
    const next = triggerAt(target);
    if (next?.matches(":focus-visible") === true) enter(next);
  });
  document.addEventListener("focusout", ({ target }) => {
    if (target === trigger && !trigger.matches(":hover")) leave();
  });
  document.addEventListener("click", hide, true);
  document.addEventListener(
    "keydown",
    ({ key }) => {
      if (key === "Escape") hide();
    },
    true,
  );
  // Focus can scroll its control into view, which must not cancel a tooltip still on its way.
  window.addEventListener(
    "scroll",
    () => {
      if (tip?.isConnected === true) hide();
    },
    { capture: true, passive: true },
  );
}

export {};
