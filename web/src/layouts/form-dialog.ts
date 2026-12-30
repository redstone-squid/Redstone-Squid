import { mount, unmount } from "svelte";
import FormDialog from "./FormDialog.svelte";
import { readPage } from "./in-place";

/** A form page's parts, ready to show in a dialog. */
export type FormPage = { title: string; description?: string; body: Element };

/** Attributes that point at other elements by ID. */
const REFERENCES = [
  "for",
  "form",
  "list",
  "popovertarget",
  "aria-labelledby",
  "aria-describedby",
  "aria-controls",
  "aria-errormessage",
];

/** Take the main content of `page`, loaded from `url`, with its heading apart. */
export function readFormPage(page: Document, url: string): FormPage | null {
  const body = page.querySelector("#main-content");
  const heading = body?.querySelector("h1");
  if (body == null || heading == null) return null;
  const header = heading.closest("header") ?? heading;
  const title = heading.textContent.trim();
  const description = header.querySelector("p")?.textContent.trim();
  header.remove();
  // Generated IDs repeat between pages, so keep these apart from the page underneath.
  for (const element of body.querySelectorAll("[id]")) element.id = `dialog-${element.id}`;
  for (const name of REFERENCES) {
    for (const element of body.querySelectorAll(`[${name}]`)) {
      const ids = (element.getAttribute(name) ?? "").split(/\s+/);
      element.setAttribute(name, ids.map((id) => `dialog-${id}`).join(" "));
    }
  }
  for (const form of body.querySelectorAll("form"))
    form.setAttribute("action", new URL(form.getAttribute("action") ?? "", url).href);
  const content = document.createElement("div");
  content.append(...body.childNodes);
  return { title, description, body: content };
}

let shown: Record<string, unknown> | undefined;

/**
 * Open the form page `link` leads to in a dialog. Pages with islands, such as a report's human
 * check, and pages that redirect, such as to sign-in, open normally.
 */
export async function showFormDialog(link: HTMLAnchorElement): Promise<void> {
  const menu = link.closest<HTMLElement>("[popover]");
  const opener =
    menu === null
      ? link
      : document.querySelector<HTMLElement>(`[popovertarget="${CSS.escape(menu.id)}"]`);
  const response = await fetch(link.href);
  const page = await readPage(response);
  const plain =
    page.querySelector("main form") !== null && !page.querySelector("main astro-island");
  const form = response.ok && !response.redirected && plain ? readFormPage(page, link.href) : null;
  if (form === null) {
    location.assign(link.href);
    return;
  }
  // Scripts of a page shown in a dialog don't run by themselves.
  if (form.body.querySelector("[data-suggest-people]") !== null)
    void import("@/features/access/suggest-people");
  menu?.hidePopover();
  if (shown !== undefined) void unmount(shown);
  shown = mount(FormDialog, {
    target: document.body,
    props: { page: form, url: link.href, opener },
  });
}
