import { floatingPanelClass } from "@/ui/overlays/styles";

const DURATION = 6000;
let toast: HTMLElement | undefined;

/**
 * Show a copy of `notice` at the foot of the window for a few seconds, for an outcome whose
 * own notice is scrolled out of view. Only sighted visitors need the copy, so it is hidden from
 * screen readers.
 */
export function showToast(notice: Element): void {
  toast?.remove();
  const panel = document.createElement("div");
  panel.popover = "manual";
  panel.ariaHidden = "true";
  panel.className = `${floatingPanelClass} inset-x-0 top-auto bottom-4 mx-auto w-fit p-0`;
  const copy = notice.cloneNode(true) as Element;
  copy.removeAttribute("role");
  panel.append(copy);
  document.body.append(panel);
  panel.showPopover();
  toast = panel;
  setTimeout(() => panel.remove(), DURATION);
}
