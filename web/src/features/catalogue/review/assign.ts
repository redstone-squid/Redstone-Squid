// Decisions replace the page's content in place, so listen on the document.
function showUnavailable(media: EventTarget | null): void {
  if (!(media instanceof HTMLVideoElement) || !media.matches("[data-preview] video")) return;
  const warning = media.parentElement?.querySelector("p");
  if (warning) warning.hidden = false;
}
// Error events do not bubble.
document.addEventListener("error", (event) => showUnavailable(event.target), true);
for (const media of document.querySelectorAll("video")) {
  if (media.error !== null) showUnavailable(media);
}

document.addEventListener(
  "submit",
  (event) => {
    if (!(event.target instanceof HTMLFormElement) || !event.target.matches("[data-assign]"))
      return;
    event.preventDefault();
    void assign(event.target);
  },
  // Before the layout's handler, which posts every other form.
  true,
);

async function assign(form: HTMLFormElement) {
  const button = form.querySelector("button");
  const status = form.querySelector<HTMLElement>('[role="status"]');
  const error = form.querySelector<HTMLElement>('[role="alert"]');
  if (!button || !status || !error) return;
  button.disabled = true;
  status.hidden = false;
  error.hidden = true;
  try {
    for (let attempt = 0; attempt < 30; attempt++) {
      const response = await fetch(window.location.href, {
        method: "POST",
        body: new FormData(form),
        headers: { Accept: "application/json" },
      });
      if (response.status === 204) {
        const { swapPage } = await import("@/ui/lib/page-swap");
        await swapPage(new URL(window.location.href));
        return;
      }
      if (response.status !== 202) {
        const result: unknown = await response.json();
        if (
          result !== null &&
          typeof result === "object" &&
          "message" in result &&
          typeof result.message === "string"
        )
          error.textContent = result.message;
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 3000));
    }
  } catch {
    // The form already includes a retry message for network failures.
  }
  button.disabled = false;
  status.hidden = true;
  error.hidden = false;
}
