import { mount, type ComponentProps } from "svelte";
import SearchDialog from "./SearchDialog.svelte";

let dialog: { show: () => void } | undefined;

/**
 * Open the site search dialog, mounting it on first use with `props`, the JSON the header
 * renders into its `data-header-search` attribute.
 */
export function showSearchDialog(props: string): void {
  dialog ??= mount(SearchDialog, {
    target: document.body,
    props: JSON.parse(props) as ComponentProps<typeof SearchDialog>,
  }) as { show: () => void };
  dialog.show();
}
