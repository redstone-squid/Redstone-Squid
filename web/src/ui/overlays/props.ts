import type { LucideIcon } from "@lucide/svelte";
import type { Snippet } from "svelte";
import type { BoxSize, BoxVariant } from "@/ui/actions/styles";

/**
 * The button that opens an overlay. `label` is its text, or its name when `iconOnly`; `name`
 * replaces the accessible name when the text alone is ambiguous. The `text` variant has no box:
 * use it for how a page is shown, such as its sort order, so filters and actions stand out.
 * `segment` is a `SegmentedControl`'s menu, highlighted while `current`.
 */
export type OverlayTrigger = {
  label: string;
  name?: string;
  lang?: string;
  disabled?: boolean;
  /** Such as a maximum width, which cuts a long label short. */
  class?: string;
} & (
  | { variant: "text"; iconOnly?: false; icon?: LucideIcon }
  | { variant: "segment"; current: boolean; iconOnly?: false; icon?: LucideIcon }
  | {
      variant?: BoxVariant;
      size?: BoxSize;
      iconOnly?: false;
      icon?: LucideIcon;
      /** Shows a person's picture, or their initials, in place of `icon`. */
      avatar?: { src: string | null; name: string };
    }
  | {
      variant?: BoxVariant;
      size?: BoxSize;
      iconOnly: true;
      icon: LucideIcon;
      /** A short count on the button's corner; `name` must say it too. */
      badge?: string;
    }
);

/** Props shared by `Dialog` and `Sheet`. */
export type ModalProps = {
  open?: boolean;
  title: string;
  description?: string;
  closeLabel: string;
  /** Omit for a dialog opened from code through `open`. */
  trigger?: OverlayTrigger;
  /** A page doing the same task, which the trigger links to until the island hydrates. */
  fallbackHref?: string;
  children: Snippet;
  /** Actions pinned below the scrolling body. */
  footer?: Snippet;
  /** False ignores Escape, outside clicks, and the close button, as while saving. */
  dismissible?: boolean;
  /** A selector inside the dialog to focus on open, or its first form field. */
  initialFocus?: "first-field" | (string & {});
  /** Where focus goes on close when the trigger is gone, as after deleting its row. */
  returnFocus?: () => HTMLElement | null | undefined;
  onOpenChange?: (open: boolean) => void;
};

/**
 * One row of a `Menu`. An item runs `onSelect`, follows `href`, or posts a form to `action`.
 * `current` marks the active choice, such as the page's language. `lang` applies to `label`
 * only; `description` is a muted second line in the page's language.
 */
export type MenuItem =
  | {
      kind?: "item";
      label: string;
      description?: string;
      href?: string;
      action?: string;
      onSelect?: () => void;
      icon?: LucideIcon;
      danger?: boolean;
      disabled?: boolean;
      current?: boolean;
      lang?: string;
      /** `href` is a form page to open in a dialog. */
      formDialog?: boolean;
      /** The key that picks it; see `lib/hotkeys`. Only `nojs` menus are on the page while closed. */
      hotkey?: string;
    }
  | {
      kind: "checkbox";
      label: string;
      checked: boolean;
      onCheckedChange: (checked: boolean) => void;
      disabled?: boolean;
    }
  | { kind: "separator" };

/** A link in a `Picker`. Without `href` it stays in the list but can't be picked. */
export type PickerItem = { label: string; description?: string; href?: string; current?: boolean };
/**
 * One list a switch at the top of the panel picks, such as an edition's versions. `href` opens
 * it without JavaScript. `rest` lists once hydrated after `items`; without JavaScript a link
 * to `restHref` stands in for it.
 */
export type PickerSet = {
  label: string;
  href: string;
  current?: boolean;
  items: PickerItem[];
  rest?: PickerItem[];
  restHref?: string;
};
