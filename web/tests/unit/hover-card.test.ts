import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { closeHoverCard, defineHoverCard, hoverCard } from "@/ui/overlays/hover-card";

const show = vi.fn();
const hide = vi.fn();
const fill = vi.fn((value: string, panel: HTMLElement) => {
  panel.textContent = value;
  return value !== "empty";
});
// jsdom has no popovers, and the shell only listens where the browser has them.
HTMLElement.prototype.showPopover = show;
HTMLElement.prototype.hidePopover = hide;
defineHoverCard("test", fill);
const { matches } = Element.prototype as { matches: (this: Element, selector: string) => boolean };

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(HTMLElement.prototype, "matches").mockImplementation(function (
    this: HTMLElement,
    selector: string,
  ) {
    if (selector === ":popover-open") return show.mock.calls.length > hide.mock.calls.length;
    if (selector === ":focus-visible" || selector === ":hover") return false;
    return matches.call(this, selector);
  });
});
afterEach(() => {
  closeHoverCard();
  document.querySelectorAll("a").forEach((link) => link.remove());
  show.mockClear();
  hide.mockClear();
  fill.mockClear();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function card() {
  const element = document.querySelector<HTMLElement>("body > div");
  if (!element) throw new Error("Expected the hover card");
  return element;
}

function link(value: string) {
  const anchor = document.createElement("a");
  anchor.href = "/builds/1";
  const marker = document.createElement("span");
  marker.dataset.hoverCard = hoverCard("test", value);
  anchor.append(marker);
  document.body.append(anchor);
  return { anchor, marker };
}

it("opens after the pointer rests, ignores touch, and stays open while the card is hovered", async () => {
  const { marker } = link("first");
  marker.dispatchEvent(new PointerEvent("pointerover", { bubbles: true, pointerType: "touch" }));
  await vi.advanceTimersByTimeAsync(350);
  expect(fill).not.toHaveBeenCalled();

  marker.dispatchEvent(new PointerEvent("pointerover", { bubbles: true, pointerType: "mouse" }));
  await vi.advanceTimersByTimeAsync(350);
  expect(fill).toHaveBeenCalledWith("first", expect.any(HTMLElement), expect.any(AbortSignal));
  expect(show).toHaveBeenCalledOnce();

  card().dispatchEvent(new PointerEvent("pointermove", { bubbles: true }));
  await vi.advanceTimersByTimeAsync(120);
  expect(hide).not.toHaveBeenCalled();
  document.body.dispatchEvent(new PointerEvent("pointermove", { bubbles: true }));
  await vi.advanceTimersByTimeAsync(120);
  expect(hide).toHaveBeenCalledOnce();
});

it("moves straight to the next link, places the card above a low link, and closes on Escape", async () => {
  const first = link("first");
  first.marker.dispatchEvent(new PointerEvent("pointerover", { bubbles: true }));
  await vi.advanceTimersByTimeAsync(350);
  const second = link("second");
  vi.spyOn(second.anchor, "getBoundingClientRect").mockReturnValue(
    new DOMRect(25, window.innerHeight - 20, 10, 20),
  );
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(50);
  second.marker.dispatchEvent(new PointerEvent("pointerover", { bubbles: true }));
  await vi.advanceTimersByTimeAsync(0);
  expect(fill).toHaveBeenLastCalledWith("second", expect.any(HTMLElement), expect.any(AbortSignal));
  expect(card().style.top).toBe(`${String(window.innerHeight - 70)}px`);

  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  expect(hide).toHaveBeenCalledTimes(2);
});

it("shows nothing when the kind has nothing to show", async () => {
  link("empty").marker.dispatchEvent(new PointerEvent("pointerover", { bubbles: true }));
  await vi.advanceTimersByTimeAsync(350);
  expect(fill).toHaveBeenCalledOnce();
  expect(show).not.toHaveBeenCalled();
});
