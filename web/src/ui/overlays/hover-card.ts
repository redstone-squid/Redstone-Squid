/**
 * Hover cards: a preview of where a link goes, shown once the pointer rests on the link or
 * keyboard focus reaches it. Pages render on the server, so a link opts in with a marker
 * instead of hydrating: `data-hover-card="kind:value"` on the link or on an element inside it.
 * The kind's `show`, registered with `defineHoverCard`, fills the card for that value.
 *
 * One card is open at a time, in a hint popover so it leaves open menus alone. Touch never
 * opens one, because a tap follows the link. A card only previews its destination: it stays out
 * of the tab order and the accessibility tree, and the link works the same without it.
 */

/**
 * Fill `panel` for `value` and resolve whether there is anything to show. Release what it
 * creates when `signal` aborts, which happens when the card closes or moves to another link.
 */
type HoverCardShow = (
  value: string,
  panel: HTMLElement,
  signal: AbortSignal,
) => boolean | Promise<boolean>;

const HOVER_CARD_ATTRIBUTE = "data-hover-card";
// The card's content starts loading once the pointer rests this long, so passing over a list of
// links fetches nothing, and is shown no sooner than OPEN_DELAY after the pointer arrived.
const LOAD_DELAY = 80;
const OPEN_DELAY = 250;
// Long enough for the pointer to cross from the link to the card.
const CLOSE_DELAY = 120;

const kinds = new Map<string, HoverCardShow>();
// The popover keeps the card open while hovered. Its content is inert, so the pointer lands on
// the popover itself and the card stays out of the tab order and the accessibility tree.
let panel: { popover: HTMLElement; content: HTMLElement } | undefined;
let active: { link: Element; listeners: AbortController } | undefined;
let hideTimer: number | undefined;

/** The value a hover card shows, for a link or for an element inside one. */
export const hoverCard = (kind: string, value: string | number): string => `${kind}:${value}`;

export function defineHoverCard(kind: string, show: HoverCardShow): void {
  if (kinds.size === 0 && "showPopover" in HTMLElement.prototype) listen();
  kinds.set(kind, show);
}

/** Close the open card, such as when its image fails to load. */
export function closeHoverCard(): void {
  forget();
  if (panel?.popover.matches(":popover-open") === true) panel.popover.hidePopover();
}

/** Stop tracking the link, cancelling a card still on its way. */
function forget() {
  keep();
  active?.listeners.abort();
  active = undefined;
}

function keep() {
  window.clearTimeout(hideTimer);
  hideTimer = undefined;
}

function leave() {
  hideTimer ??= window.setTimeout(closeHoverCard, CLOSE_DELAY);
}

function trigger(target: EventTarget | null) {
  const link = target instanceof Element ? target.closest("a[href]") : null;
  const marker = link?.matches(`[${HOVER_CARD_ATTRIBUTE}]`)
    ? link
    : link?.querySelector(`[${HOVER_CARD_ATTRIBUTE}]`);
  const spec = marker?.getAttribute(HOVER_CARD_ATTRIBUTE);
  if (link == null || spec == null || spec === "") return undefined;
  const split = spec.indexOf(":");
  const show = kinds.get(spec.slice(0, split));
  return show && { link, show, value: spec.slice(split + 1) };
}

function listen() {
  document.addEventListener("pointerover", (event) => {
    if (event.pointerType === "touch") return;
    const found = trigger(event.target);
    if (found) open(found);
  });
  document.addEventListener("focusin", (event) => {
    const found = trigger(event.target);
    if (found?.link.matches(":focus-visible")) open(found);
  });
  document.addEventListener("focusout", (event) => {
    if (active?.link === event.target && !active.link.matches(":hover")) leave();
  });
}

function createPanel() {
  const popover = document.createElement("div");
  popover.popover = "hint";
  if (popover.popover !== "hint") popover.popover = "auto";
  popover.className =
    "fixed inset-auto m-0 max-h-dvh w-80 max-w-full overflow-hidden rounded-sm shadow-overlay";
  // The browser light-dismisses popovers too; reset so the next hover opens it again. This must
  // be `beforetoggle`, which fires during hidePopover: `toggle` comes later and would cancel
  // the card that replaced this one.
  popover.addEventListener("beforetoggle", (event) => {
    if (event.newState === "closed") forget();
  });
  const content = document.createElement("div");
  content.inert = true;
  popover.append(content);
  document.body.append(popover);
  return { popover, content };
}

function open({ link, show, value }: { link: Element; show: HoverCardShow; value: string }) {
  keep();
  if (active?.link === link) return;
  // Moving straight from one open card to the next link needs no second wait.
  const warm = panel?.popover.matches(":popover-open") === true;
  closeHoverCard();
  const listeners = new AbortController();
  const signal = listeners.signal;
  active = { link, listeners };
  // Only scrolling that moves the link closes the card; a drifting marquee elsewhere must not.
  window.addEventListener(
    "scroll",
    (event) => {
      const target = event.target;
      if (target === document || (target instanceof Node && target.contains(link))) {
        closeHoverCard();
      }
    },
    { signal, capture: true },
  );
  window.addEventListener("resize", closeHoverCard, { signal });
  document.addEventListener(
    "keydown",
    (event) => {
      if (event.key === "Escape") closeHoverCard();
    },
    { signal },
  );
  // Focus can open a card while the pointer is elsewhere, so pointerout may never come; any
  // movement away from the link and its card dismisses it.
  document.addEventListener(
    "pointermove",
    (event) => {
      const target = event.target as Node;
      if (link.contains(target) || panel?.popover.contains(target) === true) keep();
      else leave();
    },
    { signal },
  );
  void reveal(link, show, value, signal, warm);
}

/** Load the card while the open delay runs, then show it beside `link` unless `signal` aborted. */
async function reveal(
  link: Element,
  show: HoverCardShow,
  value: string,
  signal: AbortSignal,
  warm: boolean,
) {
  const opening = delay(warm ? 0 : OPEN_DELAY, signal);
  await delay(warm ? 0 : LOAD_DELAY, signal);
  if (signal.aborted) return;
  const { popover, content } = (panel ??= createPanel());
  content.replaceChildren();
  const shown = await Promise.resolve(show(value, content, signal)).catch(() => false);
  await opening;
  // TypeScript keeps the narrowing from before the awaits, but the signal may have aborted since.
  // eslint-disable-next-line @typescript-eslint/no-unnecessary-condition
  if (!shown || signal.aborted) return;
  popover.showPopover();
  place(popover, link.getBoundingClientRect());
}

/** Resolve after `ms`, or as soon as `signal` aborts. */
function delay(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve) => {
    const timer = window.setTimeout(resolve, ms);
    signal.addEventListener("abort", () => (window.clearTimeout(timer), resolve()), { once: true });
  });
}

/** Below the link, or above it when there is no room, kept inside the viewport. */
function place(card: HTMLElement, anchor: DOMRect) {
  const width = document.documentElement.clientWidth;
  card.style.left = `${Math.max(0, Math.min(anchor.left, width - card.offsetWidth))}px`;
  card.style.top = `${
    anchor.bottom + card.offsetHeight <= window.innerHeight
      ? anchor.bottom
      : Math.max(0, anchor.top - card.offsetHeight)
  }px`;
}
