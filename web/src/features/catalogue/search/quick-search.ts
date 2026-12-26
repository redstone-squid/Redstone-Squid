import { mount, unmount, type ComponentProps } from "svelte";
import QuickSearchDialog from "./QuickSearchDialog.svelte";
import QuickSearchPanel from "./QuickSearchPanel.svelte";

type Shown = { show: (previous?: Element | null) => void };
type DialogProps = ComponentProps<typeof QuickSearchDialog>;

let dialog: { show: (trigger?: HTMLElement) => void } | undefined;
let panel: { field: HTMLInputElement; shown: Shown } | undefined;

document.addEventListener("astro:after-swap", () => {
  if (panel === undefined || panel.field.isConnected) return;
  void unmount(panel.shown);
  panel = undefined;
});

/** Search in a dialog, for when the header's field is off screen. */
export function showSearchDialog(props: string, trigger: Element | null): void {
  dialog ??= mount(QuickSearchDialog, {
    target: document.body,
    props: JSON.parse(props) as DialogProps,
  }) as NonNullable<typeof dialog>;
  dialog.show(trigger instanceof HTMLElement ? trigger : undefined);
}

/**
 * Show results under the header's `field`, if it still has focus. Escape returns to `previous`,
 * the element focused before it; omit that when the field already had focus.
 */
export function showSearchPanel(
  props: string,
  field: HTMLInputElement,
  previous?: Element | null,
): void {
  const target = field.closest("search");
  if (target === null || document.activeElement !== field) return;
  // Updating a page in place can replace the header.
  if (panel?.field !== field) {
    if (panel !== undefined) void unmount(panel.shown);
    const shown = mount(QuickSearchPanel, {
      target,
      props: { ...(JSON.parse(props) as DialogProps), field, root: target },
    }) as Shown;
    panel = { field, shown };
  }
  panel.shown.show(previous);
}
