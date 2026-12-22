for (const media of document.querySelectorAll<HTMLVideoElement>("[data-preview] video")) {
  const unavailable = () => {
    const warning = media.parentElement?.querySelector("p");
    if (warning) warning.hidden = false;
  };
  media.addEventListener("error", unavailable);
  if (media.error !== null) unavailable();
}

for (const form of document.querySelectorAll<HTMLFormElement>("form[data-assign]")) {
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void assign(form);
  });
}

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
        window.location.replace(window.location.href);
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
