const settings = document.querySelector("#settings");
const live = document.querySelector("#live > div");
const before = document.querySelector("#before");
const pin = document.querySelector("#pin");
const feedback = document.querySelector('[role="status"]');
const dialog = document.querySelector("dialog");
const fields = document.querySelector("#fields");
const socket = new WebSocket(`ws://${location.host}/session${location.search}`);
let frame;
let pending = false;
let lastAction;

settings.addEventListener("change", (event) => {
  if (event.target.name === "screen")
    settings.elements.scenario.disabled = true;
  settings.requestSubmit();
});

function send(data) {
  if (pending || socket.readyState !== WebSocket.OPEN) return;
  pending = true;
  feedback.textContent = "";
  socket.send(
    JSON.stringify({
      id: frame.id,
      generation: frame.generation,
      scope: frame.name,
      ...data,
    }),
  );
}

function showComparison() {
  const snapshot = JSON.parse(sessionStorage.getItem("snapshot"));
  before.hidden = !snapshot;
  pin.textContent = snapshot ? "Remove comparison" : "Pin for comparison";
  if (snapshot) {
    before.querySelector("h2").textContent = snapshot.title;
    before.querySelector("div").innerHTML = snapshot.html;
  }
}
showComparison();
pin.onclick = () => {
  if (!before.hidden) sessionStorage.removeItem("snapshot");
  else {
    const title = document.querySelector("#live h2").textContent;
    sessionStorage.setItem(
      "snapshot",
      JSON.stringify({ title, html: live.innerHTML }),
    );
  }
  showComparison();
};

function showModal(modal) {
  document.querySelector("#title").textContent = modal.title;
  fields.replaceChildren();
  for (const { label, description, component } of modal.components) {
    const field = document.createElement("label");
    field.textContent = label;
    if (description) {
      const help = document.createElement("small");
      help.textContent = description;
      field.append(help);
    }
    let input;
    if (!component) continue;
    if (component.options) {
      input = document.createElement("select");
      input.multiple = component.type === 22 || component.max_values > 1;
      if (!input.multiple) {
        const prompt = new Option(component.placeholder || "Choose…", "");
        prompt.dataset.squidPrompt = "true";
        input.add(prompt);
      }
      for (const option of component.options) {
        input.add(
          new Option(option.label, option.value, false, option.default),
        );
      }
    } else if (component.type === 23) {
      input = document.createElement("input");
      input.type = "checkbox";
      input.checked = component.default;
    } else if (component.type === 4) {
      input = document.createElement(
        component.style === 2 ? "textarea" : "input",
      );
      input.placeholder = component.placeholder || "";
      input.value = component.value || "";
      if (component.min_length) input.minLength = component.min_length;
      if (component.max_length) input.maxLength = component.max_length;
    } else {
      feedback.textContent = `${label} needs a Discord client.`;
      return;
    }
    input.name = component.custom_id;
    input.required = component.required;
    field.append(input);
    fields.append(field);
  }
  dialog.showModal();
}
function cancel() {
  send({ cancel: true });
  dialog.close();
}
dialog.querySelector("button").onclick = cancel;
dialog.oncancel = cancel;
dialog.querySelector("form").onsubmit = (event) => {
  event.preventDefault();
  const values = {};
  for (const input of fields.querySelectorAll("input,textarea,select")) {
    if (input.type === "checkbox") values[input.name] = input.checked;
    else if (input.tagName === "SELECT")
      values[input.name] = selectedValues(input);
    else values[input.name] = input.value;
  }
  send({ submit: frame.modal.custom_id, fields: values });
  dialog.close();
};

function selectedValues(select) {
  return Array.from(select.selectedOptions)
    .filter((o) => !o.disabled && !o.dataset.squidPrompt)
    .map((o) => o.value);
}

function choose(select) {
  const values = selectedValues(select);
  const { squidAction, squidMin, squidMax } = select.dataset;
  if (values.length < Number(squidMin) || values.length > Number(squidMax)) {
    feedback.textContent = `Select ${squidMin}–${squidMax} options.`;
    return;
  }
  lastAction = squidAction;
  send({ action: squidAction, values });
}

function render() {
  const { name, generation, html, actions, budget, events, payload, child } =
    frame;
  const inspecting = live.querySelector("details")?.open;
  document.querySelector("#live h2").textContent =
    `${name} · ${settings.elements.scenario.value} · ${settings.elements.locale.value}`;
  live.innerHTML = html;
  if (child) {
    const dismiss = document.createElement("button");
    dismiss.textContent = "← Parent message";
    dismiss.onclick = () => send({ dismiss: true });
    live.prepend(dismiss);
  }
  for (const control of live.querySelectorAll("button.squid-button,select")) {
    const action = control.dataset.squidAction;
    control.title = action || control.dataset.routeId || "";
    if (!actions.includes(action) || control.dataset.squidEntity) {
      control.disabled = true;
      control.title += " · Requires a connected bot";
    } else if (control.tagName === "BUTTON") {
      control.onclick = () => {
        lastAction = action;
        send({ action });
      };
    } else if (control.multiple) {
      const apply = document.createElement("button");
      apply.textContent = "Confirm selection";
      apply.disabled = control.disabled;
      apply.onclick = () => choose(control);
      control.after(apply);
    } else control.onchange = () => choose(control);
    if (action && action === lastAction) control.focus({ preventScroll: true });
  }
  const metrics = document.createElement("p");
  metrics.textContent = Object.entries(budget)
    .map(
      ([key, [used, limit]]) => `${used}/${limit} ${key.replaceAll("_", " ")}`,
    )
    .join(" · ");
  const inspect = document.createElement("details");
  const heading = document.createElement("summary");
  heading.textContent = `Inspect render ${generation} · ${actions.length} actions · ${events.length} layout events`;
  const report = document.createElement("pre");
  report.textContent = [
    ...events,
    "Actions\n" + actions.join("\n"),

    "Component state\n" + JSON.stringify(frame.inspection.components, null, 2),
    "Discord payload\n" + JSON.stringify(payload, null, 2),
  ].join("\n\n");
  inspect.open = Boolean(inspecting);
  inspect.append(heading, report);
  live.append(metrics, inspect);
  pin.disabled = false;
}

socket.onmessage = ({ data }) => {
  const incoming = JSON.parse(data);
  if (incoming.choices) {
    for (const [name, choices] of Object.entries(incoming.choices)) {
      const select = settings.elements[name];
      for (const choice of choices) select.add(new Option(choice, choice));
      select.value = incoming.selected[name];
    }
    return;
  }
  pending = false;
  if (incoming.error || incoming.closed) {
    feedback.textContent =
      incoming.error || "Screen closed. Restart for a fresh session.";
    live.inert = true;
    return;
  }
  frame = incoming;
  feedback.textContent = frame.reason || frame.notice;
  render();
  if (frame.modal && !dialog.open) showModal(frame.modal);
};
socket.onclose = async ({ code }) => {
  live.inert = true;
  if (code === 1012) {
    dialog.close();
    feedback.textContent = "Source changed. Restarting preview…";
    for (let attempt = 0; attempt < 60; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      try {
        const response = await fetch("/", {
          method: "HEAD",
          cache: "no-store",
        });
        if (response.ok) return location.reload();
      } catch {
        // The new process is still importing the bot.
      }
    }
    feedback.textContent = "Restart failed. Check the preview terminal.";
    return;
  }
  if (!feedback.textContent || feedback.textContent === "Connecting…")
    feedback.textContent = "Preview disconnected. Restart to reconnect.";
};
