<script lang="ts" generics="T">
  import { onMount, setContext, type Snippet } from "svelte";
  import { cancelPageSwap, PAGE_SWAP, swapPage, type PageSwapDetail } from "@/ui/lib/page-swap";
  import { LIVE_FILTERS, type LiveFilters } from "./live-filters";

  /**
   * A listing's row of filters, usually `FilterButton`s, that applies each change at once.
   * Hydrated, it catches the row's same-page links and its forms' changes and submits, and
   * shows the result with `swapPage`, so the page around it must mark its URL-dependent
   * regions. A link, a submit, or answering a panel's only question (a radio or select) closes
   * the panel; other changes keep it open. Changes inside one open panel share one history
   * entry. Before hydration the links and forms work natively, and each `FilterPanel` keeps
   * its Apply button.
   *
   * `data` is whatever the bar needs from the server, such as the choices and their counts.
   * After each swap, `onswap` receives the new URL and the new page's `data`.
   */
  type Props = {
    /** Names the bar on its page, so a swap finds its new `data`. */
    name: string;
    data: T;
    onswap: (url: URL, data: T) => void;
    children: Snippet;
  };
  let { name, data, onswap, children }: Props = $props();

  let hydrated = $state(false);
  setContext<LiveFilters>(LIVE_FILTERS, {
    get hydrated() {
      return hydrated;
    },
  });

  // The open panel, and whether a change in it has added its history entry yet.
  let panel: Element | null = null;
  let recorded = false;
  let timer: ReturnType<typeof setTimeout>;
  let editing: HTMLFormElement | null = null;

  function oninput(event: Event): void {
    const field = event.target;
    if (!(field instanceof HTMLInputElement) || !field.form?.hasAttribute("data-live-search"))
      return;
    clearTimeout(timer);
    cancelPageSwap();
    if ((event as InputEvent).isComposing) return;
    const form = field.form;
    timer = setTimeout(() => form.requestSubmit(), 250);
  }

  onMount(() => {
    hydrated = true;
    const swapped = ({ detail }: CustomEvent<PageSwapDetail>) => {
      const next = detail.document.querySelector(`[data-filter-bar="${name}"]`);
      const json = next?.getAttribute("data-filter-data");
      if (json != null) onswap(detail.url, JSON.parse(json) as T);
    };
    addEventListener(PAGE_SWAP, swapped as EventListener);
    const reset = () => {
      clearTimeout(timer);
      editing = null;
    };
    addEventListener("popstate", reset);
    return () => {
      reset();
      removeEventListener("popstate", reset);
      removeEventListener(PAGE_SWAP, swapped as EventListener);
    };
  });

  function apply(url: URL, from: Element, close: boolean): void {
    clearTimeout(timer);
    const live = from instanceof HTMLFormElement && from.hasAttribute("data-live-search");
    const source = from.closest("[popover]");
    const mode =
      (live && from === editing) || (source !== null && source === panel && recorded)
        ? "replace"
        : "push";
    editing = live ? from : null;
    if (source === panel) recorded = true;
    if (close && source instanceof HTMLElement) source.hidePopover();
    void swapPage(url, mode);
  }

  // A GET form's address, without the blank fields a native submit would send.
  function destination(form: HTMLFormElement): URL {
    const filled = [...new FormData(form)].filter(
      (entry): entry is [string, string] => typeof entry[1] === "string" && entry[1] !== "",
    );
    return new URL(`?${new URLSearchParams(filled).toString()}`, form.action);
  }

  function onclick(event: MouseEvent): void {
    if (event.defaultPrevented || event.button !== 0) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = (event.target as Element).closest<HTMLAnchorElement>("a[href]");
    if (link?.target !== "") return;
    const url = new URL(link.href);
    if (url.origin !== location.origin || url.pathname !== location.pathname) return;
    event.preventDefault();
    apply(url, link, true);
  }

  function onchange(event: Event): void {
    const field = event.target;
    // Unnamed fields, such as a list's search box, only help to pick.
    if (!(field instanceof HTMLInputElement || field instanceof HTMLSelectElement)) return;
    const form = field.form;
    if (field.name === "" || form === null || form.hasAttribute("data-live-search")) return;
    // A panel asking one question closes once it is answered.
    const single =
      (field.type === "radio" || field instanceof HTMLSelectElement) &&
      [...form.elements].every(
        (other) =>
          !(other instanceof HTMLInputElement || other instanceof HTMLSelectElement) ||
          other.type === "hidden" ||
          other.name === "" ||
          other.name === field.name,
      );
    apply(destination(form), field, single);
  }

  function onsubmit(event: SubmitEvent): void {
    event.preventDefault();
    const form = event.target as HTMLFormElement;
    apply(destination(form), form, true);
  }

  function ontogglecapture(event: Event): void {
    const { target, newState } = event as ToggleEvent;
    if (!(target instanceof Element) || !target.hasAttribute("popover")) return;
    if (newState === "open") {
      panel = target;
      recorded = false;
    } else if (target === panel) {
      panel = null;
    }
  }
</script>

<!-- The bar only listens for its controls' events as they bubble; it is not a control. -->
<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div
  data-filter-bar={name}
  data-filter-data={JSON.stringify(data)}
  class="flex min-w-0 flex-wrap items-center gap-2"
  oninput={hydrated ? oninput : undefined}
  onclick={hydrated ? onclick : undefined}
  onchange={hydrated ? onchange : undefined}
  onsubmit={hydrated ? onsubmit : undefined}
  {ontogglecapture}
>
  {@render children()}
</div>
