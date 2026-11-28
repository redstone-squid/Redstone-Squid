import { mount, type ComponentProps } from "svelte";
import CommandPalette from "./CommandPalette.svelte";

let palette: ReturnType<typeof CommandPalette> | undefined;

export function showCommandPalette(props: string, trigger: Element | null): void {
  palette ??= mount(CommandPalette, {
    target: document.body,
    props: JSON.parse(props) as ComponentProps<typeof CommandPalette>,
  });
  palette.show(trigger instanceof HTMLElement ? trigger : undefined);
}
