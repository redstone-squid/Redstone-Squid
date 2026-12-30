/**
 * Keeps what the visitor typed when page content is replaced, such as the other forms on a page
 * after one of them is sent. Only forms that post count: a GET form shows its URL's values.
 *
 * Import it with the page, so it sees every edit.
 */

type Field = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

const edited = new WeakSet<EventTarget>();
const answered = new WeakSet<HTMLFormElement>();

if (!import.meta.env.SSR) {
  document.addEventListener("input", ({ target }) => {
    if (target !== null) edited.add(target);
  });
}

/** The server has answered `form`, so the page's next values for it win over what was typed. */
export function markAnswered(form: HTMLFormElement): void {
  answered.add(form);
}

const isField = (element: Element): element is Field =>
  element.matches("input:not([type=hidden], [type=file]), select, textarea");
const isChoice = (field: Field): field is HTMLInputElement =>
  field.type === "radio" || field.type === "checkbox";

const read = (field: Field) =>
  isChoice(field)
    ? String(field.checked)
    : field instanceof HTMLSelectElement
      ? JSON.stringify([...field.selectedOptions].map(({ value }) => value))
      : field.value;

function write(field: Field, value: string): void {
  if (isChoice(field)) field.checked = value === "true";
  else if (field instanceof HTMLSelectElement) {
    const chosen = JSON.parse(value) as string[];
    const options = [...field.options];
    // An option that is gone can't be chosen again.
    if (!chosen.every((each) => options.some((option) => option.value === each))) return;
    for (const option of options) option.selected = chosen.includes(option.value);
  } else field.value = value;
}

/** What a form acts on and does. Its version changes with every save, so it doesn't count. */
const describeForm = (form: HTMLFormElement) =>
  JSON.stringify([
    form.getAttribute("action"),
    ...[...form.elements].flatMap((element) =>
      element.matches("input[type=hidden], button") &&
      !["", "etag", "revision"].includes(element.getAttribute("name") ?? "")
        ? [[element.getAttribute("name"), element.getAttribute("value")]]
        : [],
    ),
  ]);
const describeField = (field: Field) =>
  JSON.stringify([field.name, field.type, isChoice(field) ? field.value : null]);

const postForms = () =>
  [...document.querySelectorAll<HTMLFormElement>("main form")].filter(
    (form) => form.method === "post",
  );
const fieldsOf = (form: HTMLFormElement) => [...form.elements].filter(isField);

/** Find `item`'s counterpart: the one described the same, at the same place among its likes. */
function counterpart<T>(item: T, before: T[], after: T[], describe: (item: T) => string) {
  const wanted = describe(item);
  const alike = (items: T[]) => items.filter((each) => describe(each) === wanted);
  const old = alike(before);
  const now = alike(after);
  // With one of several gone, there is no telling which are left.
  return old.length === now.length ? now[old.indexOf(item)] : undefined;
}

/**
 * Note the page's edited fields. Call the result once the content is replaced to put them back
 * in the same forms.
 */
export function holdEdits(): () => void {
  const before = postForms();
  const held = before.flatMap((form) => {
    const fields = fieldsOf(form);
    return fields
      .filter((field) => edited.has(field))
      .map((field) => ({ form, fields, field, value: read(field) }));
  });
  return () => {
    if (held.length === 0) return;
    const after = postForms();
    for (const { form, fields, field, value } of held) {
      const target = counterpart(form, before, after, describeForm);
      const next =
        target && target !== form
          ? counterpart(field, fields, fieldsOf(target), describeField)
          : undefined;
      if (next === undefined) continue;
      if (read(next) !== value) {
        if (answered.has(form)) continue;
        restore(next, value);
      }
      edited.add(next);
    }
  };
}

function restore(field: Field, value: string): void {
  write(field, value);
  for (
    let details = field.closest("details");
    details !== null;
    details = details.parentElement?.closest("details") ?? null
  )
    details.open = true;
  if (!isChoice(field) && !(field instanceof HTMLSelectElement)) return;
  // Svelte takes over text typed before it hydrates, but not every choice.
  field.closest("astro-island[ssr]")?.addEventListener(
    "astro:hydrate",
    () => {
      write(field, value);
      if (field.type !== "radio" || value === "true")
        field.dispatchEvent(new Event("change", { bubbles: true }));
    },
    { once: true },
  );
}
