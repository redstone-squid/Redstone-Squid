/* global document, navigator */
// Before the first paint, so that shortcuts never show as Ctrl and then change to ⌘.
if (/Mac|iPhone|iPad/.test(navigator.platform)) document.documentElement.dataset.appleKeys = "";
