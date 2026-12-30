/**
 * Close the `nojs` menu that `link` sits in, if any, before the link opens a dialog. Returns the
 * control to focus when that dialog closes: the menu's button, or the link itself.
 */
export function leaveMenu(link: HTMLElement): HTMLElement | null {
  const menu = link.closest<HTMLElement>("[popover]");
  if (menu === null) return link;
  menu.hidePopover();
  return document.querySelector<HTMLElement>(`[popovertarget="${CSS.escape(menu.id)}"]`);
}
