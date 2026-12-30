import { announce } from "./announcer";

const READ = 6000;
/** Longer when there is something to press, such as Undo. */
const ACT = 20_000;
let timer: ReturnType<typeof setTimeout> | undefined;

/**
 * Float an outcome `Notice` at the foot of the window for a while and read it out. It keeps its
 * place in the document, so its buttons stay in tab order, and stays while hovered or focused.
 */
export function showToast(notice: HTMLElement): void {
  // The announcement replaces its live region, which would stay silent or speak twice.
  announce(notice.textContent.trim());
  notice.removeAttribute("role");
  notice.dataset.outcome = "shown";
  notice.popover = "manual";
  if (!notice.matches(":popover-open")) notice.showPopover();

  const duration = notice.querySelector("a[href], button") === null ? READ : ACT;
  const wait = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (notice.matches(":hover, :focus-within")) wait();
      else notice.hidePopover();
    }, duration);
  };
  wait();
}
