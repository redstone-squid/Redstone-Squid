import type { SuggestionPage } from "@/generated/types.gen";

/**
 * Suggests people in the `who` field of an access change as they are typed. The field's
 * `data-suggest-people` is the API's address, and its `datalist` already holds the Discord
 * roles. A suggestion that names just one person or role fills in the form's `subject`, so the
 * form needn't ask who was meant.
 */
let timer: ReturnType<typeof setTimeout> | undefined;
let request: AbortController | undefined;

document.addEventListener("input", ({ target }) => {
  if (!(target instanceof HTMLInputElement)) return;
  const { suggestPeople: address } = target.dataset;
  const { list } = target;
  if (address === undefined || list === null) return;

  const query = target.value.trim();
  const named = [...list.querySelectorAll("option")].filter(({ value }) => value === target.value);
  const subject = target.form?.elements.namedItem("subject");
  if (subject instanceof HTMLInputElement)
    subject.value = named.length === 1 ? (named[0]?.dataset.subject ?? "") : "";

  clearTimeout(timer);
  request?.abort();
  if (named.length > 0 || query.length < 2 || query.startsWith("@")) return;
  timer = setTimeout(() => {
    request = new AbortController();
    void suggest(new URL(address, location.href), query, list, request.signal);
  }, 200);
});

async function suggest(url: URL, query: string, list: HTMLElement, signal: AbortSignal) {
  url.search = new URLSearchParams({ q: query, limit: "10" }).toString();
  try {
    const response = await fetch(url, { credentials: "include", signal });
    // Naming people needs a permission of its own. The form still searches when it is sent.
    if (!response.ok) return;
    const { items } = (await response.json()) as SuggestionPage;
    if (signal.aborted) return;
    for (const old of list.querySelectorAll('[data-subject^="person-"]')) old.remove();
    list.prepend(
      ...items.map((person) => {
        const option = new Option(person.description ?? "", person.label);
        option.dataset.subject = `person-${person.value}`;
        return option;
      }),
    );
  } catch {
    // Aborted by a newer keystroke, or offline.
  }
}
