import { fireEvent, waitFor } from "@testing-library/svelte";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { rememberList, showPosition } from "@/features/catalogue/list-position";
import { startHotkeys } from "@/ui/lib/hotkeys";

const openSearch = vi.fn();
const show = (html: string) =>
  document.body.replaceChildren(document.createRange().createContextualFragment(html));
const find = (selector: string): HTMLElement => {
  const element = document.querySelector<HTMLElement>(selector);
  if (element === null) throw new Error(`Nothing matches ${selector}.`);
  return element;
};
beforeAll(() => {
  // jsdom has no layout. An element hidden by attribute stands in for one hidden by CSS.
  Element.prototype.checkVisibility = function () {
    return this.closest("[hidden]") === null;
  };
  Element.prototype.scrollIntoView = vi.fn();
  startHotkeys([], openSearch);
  rememberList();
});
afterEach(() => {
  document.body.replaceChildren();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

it("runs a page's shortcut only when the key isn't meant for something else", async () => {
  show(`
    <button data-hotkey="e" hidden>Hidden edit</button>
    <button data-hotkey="e" aria-disabled="true">Disabled edit</button>
    <button data-hotkey="e" id="edit">Edit</button>
    <button data-hotkey="[" id="previous">Previous</button>
    <form data-hotkey-focus="v"><button type="button" id="vote">Approve</button></form>
    <main><input type="text" id="name" /></main>`);
  const pressed = vi.fn((event: Event) => (event.target as Element).id);
  document.body.addEventListener("click", pressed);
  const press = (init: KeyboardEventInit, target: Element = document.body) =>
    fireEvent.keyDown(target, init);

  await press({ key: "e", ctrlKey: true });
  await press({ key: "e", metaKey: true });
  await press({ key: "e", isComposing: true });
  await press({ key: "e", repeat: true });
  await press({ key: "e" }, find("#name"));
  const dialog = document.createElement("div");
  dialog.role = "dialog";
  document.body.append(dialog);
  await press({ key: "e" });
  dialog.remove();
  // The second key of a jump never acts on the page, even when it goes nowhere.
  await press({ key: "g" });
  await press({ key: "e" });
  expect(pressed).not.toHaveBeenCalled();

  await press({ key: "e" });
  // A Russian layout types "у" on the E key, and a German one needs AltGr for brackets.
  await press({ key: "у", code: "KeyE" });
  await press({ key: "[", ctrlKey: true, altKey: true, modifierAltGraph: true });
  expect(pressed.mock.results.map(({ value }) => value as string)).toEqual([
    "edit",
    "edit",
    "previous",
  ]);

  await press({ key: "v" });
  expect(find("#vote")).toHaveFocus();
  expect(pressed).toHaveBeenCalledTimes(3);

  await press({ key: "/" });
  expect(openSearch).toHaveBeenCalledOnce();
});

it("links past a listing's end to the next page of results when that page fails to load", async () => {
  history.replaceState(null, "", "/search?q=door");
  show(`
    <div data-list>
      <a data-row-link href="/tags/seamless">Seamless</a>
      <a data-row-link href="/records/java/7-door?version=3">Door</a>
      <nav data-pagination><a rel="next" href="/search?q=door&page=2">Next</a></nav>
    </div>`);
  document.addEventListener("click", (event) => event.preventDefault(), { once: true });
  find("[href^='/records']").click();

  // Another version of the same record keeps its place.
  const { path, place } = JSON.parse(sessionStorage.getItem("list") ?? "null");
  history.replaceState({ place }, "", path);
  show(`
    <nav>
      <a data-list-back>Back</a>
      <a data-list-previous aria-disabled="true">Previous</a>
      <span data-list-count="%1 of %2"></span>
      <a data-list-next aria-disabled="true">Next</a>
    </nav>`);
  const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", fetch);
  showPosition(find("nav"));
  await waitFor(() => expect(fetch).toHaveBeenCalledWith("/search?q=door&page=2"));

  const link = (rel: string) => find(`[data-list-${rel}]`);
  expect(link("next")).toHaveAttribute("href", "/search?q=door&page=2");
  expect(link("next")).not.toHaveAttribute("aria-disabled");
  expect(link("back")).toHaveAttribute("href", "/search?q=door");
  // Tags have no controls, so they are no neighbour, and the listing's size is unknown.
  expect(link("previous")).toHaveAttribute("aria-disabled", "true");
  expect(find("[data-list-count]")).toBeEmptyDOMElement();
});
