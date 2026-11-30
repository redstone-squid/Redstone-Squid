import { afterEach, beforeEach, expect, it, vi } from "vitest";
import "@/features/catalogue/build-preview-hint";

const show = vi.fn();
const hide = vi.fn();
beforeEach(() => {
  show.mockClear();
  hide.mockClear();
  vi.useFakeTimers();
  HTMLElement.prototype.showPopover = show;
  HTMLElement.prototype.hidePopover = hide;
});
afterEach(() => {
  document.body.replaceChildren();
  Reflect.deleteProperty(HTMLElement.prototype, "showPopover");
  Reflect.deleteProperty(HTMLElement.prototype, "hidePopover");
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function thumbnail() {
  const link = document.createElement("a");
  const hint = document.createElement("build-preview-hint");
  hint.dataset.src = "/thumbnail.png";
  link.href = "/builds/1";
  link.append(hint);
  document.body.append(link);
  const image = document.querySelector("img");
  if (!image) throw new Error("Expected a preview image");
  return { link, hint, image };
}

it("delays loading until a pointer stays on the thumbnail, then dismisses on leaving", () => {
  const { link, image } = thumbnail();
  link.dispatchEvent(new PointerEvent("pointerenter", { pointerType: "touch" }));
  vi.advanceTimersByTime(350);
  expect(image).not.toHaveAttribute("src");
  link.dispatchEvent(new PointerEvent("pointerenter", { pointerType: "mouse" }));
  link.dispatchEvent(new PointerEvent("pointerleave"));
  vi.advanceTimersByTime(350);
  expect(image).not.toHaveAttribute("src");
  hide.mockClear();
  link.dispatchEvent(new PointerEvent("pointerenter", { pointerType: "mouse" }));
  vi.advanceTimersByTime(350);
  expect(image).toHaveAttribute("src", "/thumbnail.png");
  expect(show).toHaveBeenCalledOnce();
  link.dispatchEvent(new PointerEvent("pointerleave"));
  image.dispatchEvent(new PointerEvent("pointerenter"));
  vi.advanceTimersByTime(120);
  expect(hide).not.toHaveBeenCalled();
  image.dispatchEvent(new PointerEvent("pointerleave"));
  vi.advanceTimersByTime(120);
  expect(hide).toHaveBeenCalledOnce();
  link.remove();
  expect(image).not.toBeInTheDocument();
});

it("positions the focused preview above a low anchor and closes when the pointer moves elsewhere", () => {
  const { link, image } = thumbnail();
  vi.spyOn(link, "matches").mockImplementation((selector) => selector === ":focus-visible");
  vi.spyOn(link, "getBoundingClientRect").mockReturnValue(
    new DOMRect(25, window.innerHeight - 20, 10, 20),
  );
  vi.spyOn(image, "offsetHeight", "get").mockReturnValue(50);
  link.dispatchEvent(new FocusEvent("focus"));
  link.dispatchEvent(new PointerEvent("pointerenter", { pointerType: "mouse" }));
  vi.advanceTimersByTime(350);
  expect(image.style.top).toBe(`${String(window.innerHeight - 70)}px`);
  link.dispatchEvent(new PointerEvent("pointermove", { bubbles: true }));
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown" }));
  expect(hide).not.toHaveBeenCalled();
  document.body.dispatchEvent(new PointerEvent("pointermove", { bubbles: true }));
  expect(hide).not.toHaveBeenCalled();
  vi.advanceTimersByTime(120);
  expect(hide).toHaveBeenCalledOnce();
  link.dispatchEvent(new FocusEvent("focus"));
  vi.advanceTimersByTime(350);
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  expect(hide).toHaveBeenCalledTimes(2);
});

it("leaves a broken preview closed and cancels pending work when disconnected", () => {
  const { link, image, hint } = thumbnail();
  vi.spyOn(image, "complete", "get").mockReturnValue(true);
  link.dispatchEvent(new PointerEvent("pointerenter"));
  vi.advanceTimersByTime(350);
  expect(show).not.toHaveBeenCalled();
  image.dispatchEvent(new Event("error"));
  link.dispatchEvent(new PointerEvent("pointerenter"));
  hint.remove();
  vi.advanceTimersByTime(350);
  expect(image.isConnected).toBe(false);
  expect(show).not.toHaveBeenCalled();
});
