const props = document.querySelector<HTMLElement>("[data-command-palette]")?.dataset.commandPalette;
const mac = /Mac|iPhone|iPad/.test(navigator.platform);

document.addEventListener("keydown", (event) => {
  if (
    props === undefined ||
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
  const trigger = document.activeElement;
  void import("@/features/catalogue/command-palette").then(
    ({ showCommandPalette }) => showCommandPalette(props, trigger),
    // A missing chunk leaves the visitor on the current page.
    () => undefined,
  );
});

// Only listings, and pages that can be opened from one, load the code that keeps the place.
const controls = document.querySelector<HTMLElement>("[data-list-position]");
if (controls !== null || document.querySelector("[data-list]") !== null) {
  void import("@/features/catalogue/list-position").then(
    ({ rememberList, showPosition }) => {
      rememberList();
      if (controls !== null) showPosition(controls);
    },
    // Without the chunk, links work as usual and the controls stay disabled.
    () => undefined,
  );
}
