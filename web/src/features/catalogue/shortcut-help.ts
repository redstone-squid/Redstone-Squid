import { mount, unmount, type ComponentProps } from "svelte";
import ShortcutHelp from "./ShortcutHelp.svelte";

let shown: Record<string, unknown> | undefined;

/** Open the list of shortcuts. The page's own can change, so each opening reads them again. */
export function showShortcutHelp(props: ComponentProps<typeof ShortcutHelp>): void {
  if (shown !== undefined) void unmount(shown);
  shown = mount(ShortcutHelp, { target: document.body, props });
}
