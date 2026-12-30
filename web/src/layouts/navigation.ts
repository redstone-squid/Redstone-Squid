// The header search, and the on-demand parts of site navigation.
import type { Destination } from "@/ui/lib/hotkeys";
import { OUTCOME_FIELDS } from "@/navigation/outcome";
import { isPlainClick, isThisPage } from "@/ui/lib/navigation";
import "@/ui/lib/unsaved";

const { quickSearchProps, shortcuts } = document.body.dataset;
const mac = "appleKeys" in document.documentElement.dataset;
// A missing chunk leaves the page working as it does without JavaScript.
const ignore = () => undefined;

const SEARCH_FIELD = "[data-quick-search] input[type=search]";

function openPanel(field: HTMLInputElement, previous?: Element | null): void {
  if (quickSearchProps === undefined) return;
  void import("@/features/catalogue/search/quick-search").then(({ showSearchPanel }) => {
    showSearchPanel(quickSearchProps, field, previous);
  }, ignore);
}

/** Focus the header's search field, or search in a dialog when it is hidden or scrolled away. */
function openSearch(): void {
  if (quickSearchProps === undefined) return;
  const trigger = document.activeElement;
  const field = document.querySelector<HTMLInputElement>(SEARCH_FIELD);
  if (field !== null && field.getBoundingClientRect().bottom > 0) {
    field.focus();
    // A hidden field, or one behind an open dialog, takes no focus.
    if (document.activeElement === field) {
      field.select();
      openPanel(field);
      return;
    }
  }
  void import("@/features/catalogue/search/quick-search").then(({ showSearchDialog }) => {
    showSearchDialog(quickSearchProps, trigger);
  }, ignore);
}

document.addEventListener("focusin", ({ target, relatedTarget }) => {
  if (!(target instanceof HTMLInputElement) || !target.matches(SEARCH_FIELD)) return;
  // Coming back from the results is still the same search.
  if (relatedTarget instanceof Node && target.closest("search")?.contains(relatedTarget)) return;
  openPanel(target, relatedTarget instanceof Element ? relatedTarget : null);
});

document.addEventListener("keydown", (event) => {
  if (
    event.defaultPrevented ||
    event.isComposing ||
    event.key.toLowerCase() !== "k" ||
    !(mac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey) ||
    event.shiftKey ||
    event.altKey ||
    // Rich text editors use this shortcut to insert a link.
    (event.target instanceof HTMLElement &&
      (event.target.isContentEditable || event.target.closest("[role=textbox]") !== null))
  )
    return;
  event.preventDefault();
  openSearch();
});

/** Whether an island guards unsaved edits, so leaving must ask first. */
const hasUnsavedEdits = () => !dispatchEvent(new Event("beforeunload", { cancelable: true }));

// A form that posts to its own page shows the outcome in place. Islands that handle their own
// forms have prevented the default by now.
let native = false;
document.addEventListener("submit", (event) => {
  const { target: form, submitter } = event;
  if (event.defaultPrevented || native || !(form instanceof HTMLFormElement)) return;
  if (
    form.target !== "" ||
    submitter?.matches("[formaction], [formmethod], [formtarget], [formenctype]")
  )
    return;
  if (form.method === "get" && form.closest("[data-in-place]") !== null) {
    const url = new URL(form.getAttribute("action") ?? "", location.href);
    if (!isThisPage(url) || hasUnsavedEdits()) return;
    event.preventDefault();
    url.search = new URLSearchParams(
      [...new FormData(form, submitter)].filter(
        (field): field is [string, string] => typeof field[1] === "string",
      ),
    ).toString();
    void import("@/ui/lib/page-swap").then(
      ({ swapPage }) => swapPage(url),
      () => {
        location.assign(url);
      },
    );
    return;
  }
  if (form.method !== "post") return;
  if (!isThisPage(new URL(form.getAttribute("action") ?? "", location.href))) return;
  if (hasUnsavedEdits()) return;
  event.preventDefault();
  void import("./in-place").then(
    ({ submitInPlace }) => submitInPlace(form, submitter),
    () => {
      native = true;
      form.requestSubmit(submitter);
      native = false;
    },
  );
});

document.addEventListener("click", (event) => {
  if (!isPlainClick(event)) return;
  if (event.target.closest("[data-open-search]") !== null) {
    event.preventDefault();
    openSearch();
  } else if (event.target.closest("[data-open-shortcuts]") !== null)
    void import("@/features/catalogue/search/shortcut-help").then(({ showShortcutHelp }) => {
      showShortcutHelp({ destinations, mac, enabled: shortcuts !== "off" });
    }, ignore);
  if (event.defaultPrevented) return;
  const link = event.target.closest<HTMLAnchorElement>("a[href]");
  if (link === null) return;
  const open = () => {
    location.assign(link.href);
  };
  if (link.matches("[data-form-dialog]")) {
    event.preventDefault();
    void import("./form-dialog").then(({ showFormDialog }) => showFormDialog(link)).catch(open);
  } else if (link.closest("[data-in-place]") !== null) {
    const url = new URL(link.href);
    if (!isThisPage(url) || hasUnsavedEdits()) return;
    event.preventDefault();
    void import("@/ui/lib/page-swap").then(({ swapPage }) => swapPage(url), open);
  }
});
// Back and Forward between views swapped in place need the code that swaps them.
if ((history.state as { swapped?: boolean } | null)?.swapped === true)
  void import("@/ui/lib/page-swap").catch(ignore);

const { commands: destinations } = JSON.parse(quickSearchProps ?? '{"commands":[]}') as {
  commands: Destination[];
};
if (shortcuts !== "off")
  void import("@/ui/lib/hotkeys").then(({ startHotkeys }) => {
    startHotkeys(destinations, openSearch);
  }, ignore);

let followingLists = false;
let controls: HTMLElement | null = null;

/** Drop a form's outcome from the address once the page shows it. */
function forgetOutcome(): void {
  const url = new URL(location.href);
  if (!OUTCOME_FIELDS.some((field) => url.searchParams.has(field))) return;
  for (const field of OUTCOME_FIELDS) url.searchParams.delete(field);
  history.replaceState(history.state, "", url);
}

/** A swap can introduce a listing or replace its controls, while leaving other regions intact. */
function prepareContent(): void {
  forgetOutcome();
  const outcome = document.querySelector<HTMLElement>('#main-content [data-outcome=""]');
  if (outcome !== null)
    void import("@/ui/feedback/toast").then(
      ({ showToast }) => {
        showToast(outcome);
      },
      () => {
        // Left in the page, it is at least seen.
        delete outcome.dataset.outcome;
      },
    );
  const position = document.querySelector<HTMLElement>("[data-list-position]");
  if (!followingLists && (position !== null || document.querySelector("[data-list]") !== null)) {
    followingLists = true;
    void import("@/features/catalogue/list-position").then(({ rememberList }) => {
      rememberList();
    }, ignore);
  }
  if (position !== null && position !== controls)
    void import("@/features/catalogue/list-position").then(({ showPosition }) => {
      if (position.isConnected) showPosition(position);
    }, ignore);
  controls = position;
}
prepareContent();
document.addEventListener("astro:after-swap", prepareContent);

if (document.querySelector("[data-list-position]") !== null)
  void import("@/features/catalogue/search/recent-pages").then(({ rememberPage }) => {
    rememberPage();
  }, ignore);

// What someone looked at must not greet the next person to use this browser.
document.addEventListener("submit", (event) => {
  if (!(event.target instanceof HTMLFormElement && event.target.matches("[data-sign-out]"))) return;
  try {
    localStorage.removeItem("recent");
  } catch {
    // Blocked storage holds nothing to clear.
  }
});
