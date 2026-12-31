// Decisions replace the page's content in place, so listen on the document.
document.addEventListener("change", ({ target }) => {
  if (
    target instanceof HTMLSelectElement &&
    target.matches("[data-open-tag]") &&
    target.value !== ""
  )
    target.form?.requestSubmit();
});
