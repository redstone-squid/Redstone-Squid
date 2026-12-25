// The command palette's shortcut and buttons, and the on-demand parts of site navigation.
import type { Destination } from "@/ui/lib/hotkeys";

const { commandPalette, shortcuts } = document.body.dataset;
const mac = /Mac|iPhone|iPad/.test(navigator.platform);
// A missing chunk leaves the page working as it does without JavaScript.
const ignore = () => undefined;

function openPalette(): void {
  if (commandPalette === undefined) return;
  const trigger = document.activeElement;
  void import("@/features/catalogue/command-palette").then(({ showCommandPalette }) => {
    showCommandPalette(commandPalette, trigger);
  }, ignore);
}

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
  openPalette();
});

document.addEventListener("click", (event) => {
  if (!(event.target instanceof Element)) return;
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  if (event.target.closest("[data-open-palette]") !== null) {
    event.preventDefault();
    openPalette();
  } else if (event.target.closest("[data-open-shortcuts]") !== null)
    void import("@/features/catalogue/shortcut-help").then(({ showShortcutHelp }) => {
      showShortcutHelp({ destinations, mac, enabled: shortcuts !== "off" });
    }, ignore);
});
for (const button of document.querySelectorAll<HTMLElement>("[data-needs-script]")) {
  const keys = button.querySelector("[data-keys]");
  if (mac && keys !== null) keys.textContent = keys.textContent.replace("Ctrl ", "⌘");
  button.classList.remove("invisible");
}

const { commands: destinations } = JSON.parse(commandPalette ?? '{"commands":[]}') as {
  commands: Destination[];
};
if (shortcuts !== "off")
  void import("@/ui/lib/hotkeys").then(({ startHotkeys }) => {
    startHotkeys(destinations, openPalette);
  }, ignore);

// Only listings, and pages that can be opened from one, load the code that keeps the place.
const controls = document.querySelector<HTMLElement>("[data-list-position]");
if (controls !== null || document.querySelector("[data-list]") !== null)
  void import("@/features/catalogue/list-position").then(({ rememberList, showPosition }) => {
    rememberList();
    if (controls !== null) showPosition(controls);
  }, ignore);
if (controls !== null)
  void import("@/features/catalogue/recent-pages").then(({ rememberPage }) => {
    rememberPage();
  }, ignore);

// What someone looked at must not greet the next person to use this browser.
document.addEventListener("submit", (event) => {
  if (!(event.target instanceof HTMLFormElement && event.target.matches("[data-sign-out]"))) return;
  try {
    sessionStorage.removeItem("list");
    localStorage.removeItem("recent");
  } catch {
    // Blocked storage holds nothing to clear.
  }
});
