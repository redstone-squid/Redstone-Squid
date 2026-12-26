import type { LucideIcon } from "@lucide/svelte";
import type { Snippet } from "svelte";
import type { HTMLAnchorAttributes, HTMLButtonAttributes } from "svelte/elements";

/** What every kind of button accepts. */
export type ButtonBaseProps = Omit<HTMLButtonAttributes, "children"> &
  Omit<HTMLAnchorAttributes, keyof HTMLButtonAttributes | "children"> & {
    href?: string;
    icon?: LucideIcon;
    iconEnd?: LucideIcon;
    externalLabel?: string;
    pending?: boolean;
    pendingLabel?: string;
    children?: Snippet;
  };
