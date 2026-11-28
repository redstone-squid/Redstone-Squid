import { mount, type ComponentProps } from "svelte";
import CommandPalette from "./CommandPalette.svelte";

let palette: { show: (trigger?: HTMLElement) => void } | undefined;

export function showCommandPalette(props: string, trigger: Element | null): void {
  palette ??= mount(CommandPalette, {
    target: document.body,
    props: JSON.parse(props) as ComponentProps<typeof CommandPalette>,
  }) as NonNullable<typeof palette>;
  palette.show(trigger instanceof HTMLElement ? trigger : undefined);
}
