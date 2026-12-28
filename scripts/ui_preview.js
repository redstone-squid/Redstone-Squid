const $ = (selector) => document.querySelector(selector);
const settings = $("#settings"),
  dialog = $("#modal"),
  fields = $("#fields");
const live = $("#live > div"),
  feedback = $("#notice"),
  report = $("#report");
const session = "squid-preview:" + location.search;
let steps = JSON.parse(sessionStorage.getItem(session) || "[]");
let frames = [],
  cursor = null,
  side = "after",
  pending = null,
  socket;
let active = JSON.parse(sessionStorage.getItem(session + ":active") || "null"),
  panel = sessionStorage.getItem("panel") || "Summary",
  picking = false,
  pinned = JSON.parse(sessionStorage.getItem("comparison") || "null"),
  imported = null;
let goal = steps.length,
  breakpoint = null,
  failure = null,
  stopped = false;
const latest = () => frames.at(-1);
const index = () => cursor ?? frames.length - 1;
const current = () =>
  imported || frames[Math.max(0, index() - (side === "before" ? 1 : 0))];
const actionNodes = () =>
  Array.from(live.querySelectorAll("[data-squid-action]"));
function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}
function button(label, callback, selected) {
  const node = element("button", label);
  node.onclick = callback;
  if (selected !== undefined) node.setAttribute("aria-pressed", selected);
  return node;
}
function remember() {
  try {
    sessionStorage.setItem(session, JSON.stringify(steps));
  } catch {
    feedback.textContent =
      "The recording is too large for this tab. Save a copy before reloading.";
  }
}
function target(key, frame) {
  // Generated child ordinals change when a fresh fixture mounts. Keep the
  // authored key and owner types, and require a unique match on replay.
  const path = key.split(".");
  return path
    .map((part, i) => {
      if (!/^child-\d+$/.test(part)) return part;
      const node = frame.inspection.components.find(
        (c) => c.path === path.slice(0, i + 1).join("."),
      );
      return node ? "<" + node.name + ">" : part;
    })
    .join(".");
}
function description(step) {
  if (!step) return "Open screen";
  if (step.cancel) return "Cancel form";
  if (step.dismiss) return "Parent message";
  if (step.fields) return "Submit form";
  return step.label || (step.values ? "Select · " : "") + step.action;
}
function stop(reason) {
  pending = null;
  failure = frames.length - 1;
  stopped = true;
  dialog.close();
  render();
  feedback.textContent =
    "Stopped at step " + (failure + 1) + " · " + reason + " ";
  feedback.append(
    button("Edit step", () => edit(failure)),
    button("Retry", () => replay(steps.length)),
    button("Continue manually", () => {
      stopped = false;
      failure = null;
      goal = index();
      progress();
    }),
  );
}
function dispatch(step, replaying = false) {
  const frame = latest();
  if (
    !frame ||
    pending ||
    socket.readyState !== WebSocket.OPEN ||
    imported ||
    cursor !== null
  )
    return;
  if (frame.name !== step.scope || Boolean(frame.child) !== Boolean(step.child))
    return stop("Expected " + step.scope + ", found " + frame.name);
  const wire = {
    id: frame.id,
    generation: frame.generation,
    scope: frame.name,
  };
  if (step.fields || step.cancel) {
    if (
      !frame.modal ||
      JSON.stringify(step.inputs) !== JSON.stringify(modalKeys(frame))
    )
      return stop("The expected form is unavailable or its fields changed.");
    if (step.cancel) wire.cancel = true;
    else
      Object.assign(wire, {
        submit: frame.modal.custom_id,
        fields: step.fields,
      });
  } else if (step.dismiss) wire.dismiss = true;
  else if (!replaying) {
    // The click identifies one exact control even if multiple children
    // would match its recorded path on a fresh mount.
    wire.action = step.action;
    step.action = target(step.action, frame);
  } else {
    const matches = frame.actions.filter(
      (k) => target(k, frame) === step.action,
    );
    if (matches.length !== 1)
      return stop(
        (matches.length ? "Ambiguous" : "Missing") +
          " control " +
          step.action +
          ". Available controls · " +
          frame.actions.join(", "),
      );
    wire.action = matches[0];
  }
  if (wire.action && step.values) wire.values = step.values;
  pending = { step, replaying };
  live.inert = true;
  feedback.textContent = replaying
    ? "Replaying step " + frames.length + "…"
    : "";
  socket.send(JSON.stringify(wire));
}
function modalKeys(frame) {
  return frame.modal?.components.map((c) => c.component?.custom_id);
}
function send(data) {
  const frame = latest();
  if (frames.length > 500) {
    feedback.textContent =
      "500 steps recorded. Save this recording and restart to continue.";
    return;
  }
  const step = { scope: frame.name, child: frame.child, ...data };
  if (step.action) {
    const control = actionNodes().find(
      (c) => c.dataset.squidAction === data.action,
    );
    step.label =
      control?.tagName === "SELECT"
        ? "Select " +
          Array.from(control.selectedOptions, (o) => o.label).join(", ")
        : control?.textContent.trim();
  }
  if (step.fields || step.cancel) step.inputs = modalKeys(frame);
  dispatch(step);
}
function replay(count) {
  goal = count;
  stopped = false;
  cursor = null;
  imported = null;
  failure = null;
  side = "after";
  pending = null;
  dialog.close();
  frames = [];
  live.inert = true;
  feedback.textContent = "Starting fresh fixtures…";
  connect();
}
function progress() {
  const next = frames.length - 1;
  if (next < goal && !stopped && !latest().closed) {
    if (next !== breakpoint) {
      dispatch(steps[next], true);
      return;
    }
    stopped = true;
  }
  render();
  if (stopped && failure === null)
    feedback.textContent =
      "Paused before step " +
      (next + 1) +
      ". Step forward or replay to continue.";
  if (
    !stopped &&
    latest().modal &&
    !dialog.open &&
    !imported &&
    cursor === null
  )
    showModal(latest().modal);
}
function navigate(i, which = "after") {
  if (pending) return;
  cursor = i;
  side = which;
  imported = null;
  failure = null;
  dialog.close();
  render();
  if (i === null && latest()?.modal) showModal(latest().modal);
}
function edit(i) {
  if (!steps[i]) return;
  const box = $("#editor"),
    input = box.querySelector("textarea");
  input.value = JSON.stringify(steps[i], null, 2);
  box.querySelector("p[role]").textContent = "";
  box.querySelector("button").onclick = () => box.close();
  box.querySelector("form").onsubmit = (e) => {
    e.preventDefault();
    try {
      const change = JSON.parse(input.value);
      validate([change]);
      if (
        change.action !== steps[i].action ||
        JSON.stringify(change.values) !== JSON.stringify(steps[i].values)
      )
        delete change.label;
      steps[i] = change;
      remember();
      box.close();
      replay(steps.length);
    } catch (error) {
      box.querySelector("p[role]").textContent = error.message;
    }
  };
  box.showModal();
}
function validate(list) {
  if (
    !Array.isArray(list) ||
    list.length > 500 ||
    list.some(
      (s) =>
        !s ||
        typeof s.scope !== "string" ||
        !(s.action || s.fields || s.dismiss || s.cancel),
    )
  )
    throw Error("Expected up to 500 recorded fixture actions.");
}
function showModal(modal) {
  dialog.querySelector("button[type=submit]").disabled = false;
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
      fields.append(
        element("p", label + " needs a Discord client. Cancel to continue."),
      );
      dialog.querySelector("button[type=submit]").disabled = true;
      dialog.showModal();
      return;
    }
    input.name = component.custom_id;
    input.required = component.required;
    field.append(input);
    fields.append(field);
  }
  const draft = JSON.parse(
    sessionStorage.getItem(session + ":draft") || "null",
  );
  if (
    draft &&
    draft.step === frames.length &&
    draft.scope === latest().name &&
    JSON.stringify(draft.inputs) === JSON.stringify(modalKeys(latest()))
  ) {
    for (const input of fields.querySelectorAll("input,textarea,select")) {
      const value = draft.values[input.name];
      if (input.type === "checkbox") input.checked = value;
      else if (input.tagName === "SELECT")
        for (const option of input.options)
          option.selected = value.includes(option.value);
      else input.value = value;
    }
  }
  dialog.showModal();
}
fields.oninput = () =>
  sessionStorage.setItem(
    session + ":draft",
    JSON.stringify({
      scope: latest().name,
      step: frames.length,
      inputs: modalKeys(latest()),
      values: formValues(),
    }),
  );
function cancel() {
  send({ cancel: true });
  dialog.close();
}
dialog.querySelector("button").onclick = cancel;
dialog.oncancel = cancel;
dialog.querySelector("form").onsubmit = (event) => {
  event.preventDefault();
  send({ fields: formValues() });
  dialog.close();
};
function formValues() {
  const values = {};
  for (const input of fields.querySelectorAll("input,textarea,select")) {
    if (input.type === "checkbox") values[input.name] = input.checked;
    else if (input.tagName === "SELECT")
      values[input.name] = selectedValues(input);
    else values[input.name] = input.value;
  }
  return values;
}

function selectedValues(select) {
  return Array.from(select.selectedOptions)
    .filter((o) => !o.disabled && !o.dataset.squidPrompt)
    .map((o) => o.value);
}

function choose(select) {
  const values = selectedValues(select);
  const { squidAction: action, squidMin, squidMax } = select.dataset;
  if (values.length < Number(squidMin) || values.length > Number(squidMax)) {
    feedback.textContent = "Select " + squidMin + "–" + squidMax + " options.";
    return;
  }
  send({ action, values });
}
function focusNode(node, key = null) {
  const control = actionNodes().find((el) => el.dataset.squidAction === key);
  active = {
    path: node.path,
    key,
    label: control?.tagName === "BUTTON" ? control.textContent.trim() : null,
    scope: current().name,
    semantic: key ? target(key, current()) : null,
  };
  highlight();
  inspectFrame();
}
function highlight(hover) {
  const keys = hover || selectedKeys();
  for (const el of actionNodes())
    el.toggleAttribute("data-marked", keys.includes(el.dataset.squidAction));
}
function selectedKeys() {
  if (active?.key) return [active.key];
  const node = current()?.inspection?.components.find(
    (c) => c.path === active?.path,
  );
  return node ? Object.keys(node.controls) : [];
}
function treeRow(node, key, label) {
  const row = button(
    label,
    () => focusNode(node, key),
    active?.path === node.path && active.key === key,
  );
  row.className = key ? "control" : "component";
  row.style.paddingLeft =
    10 +
    Math.min(
      5,
      (node.path === "$" ? 0 : node.path.split(".").length) + (key ? 1 : 0),
    ) *
      13 +
    "px";
  row.onmouseenter = () => highlight(key ? [key] : Object.keys(node.controls));
  row.onmouseleave = () => highlight();
  return row;
}
function showTree() {
  const tree = $("#tree nav");
  const prev = tree.scrollTop;
  const focus = tree.contains(document.activeElement);
  tree.replaceChildren();
  const filter = $("#filter").value.toLowerCase();
  for (const node of current()?.inspection?.components || []) {
    const order = actionNodes().map((el) => el.dataset.squidAction);
    const keys = Object.keys(node.controls).sort(
      (a, b) => order.indexOf(a) - order.indexOf(b),
    );
    if (
      ![node.name, node.path, ...keys].some((k) =>
        k.toLowerCase().includes(filter),
      )
    )
      continue;
    tree.append(
      treeRow(node, null, node.name + (node.visible ? "" : " · Hidden")),
    );
    for (const key of keys) {
      const control = actionNodes().find(
        (el) => el.dataset.squidAction === key,
      );
      const label =
        control?.tagName === "BUTTON"
          ? control.textContent.trim()
          : key.split(".").at(-1);
      const duplicate =
        control &&
        actionNodes().filter((other) => other.textContent.trim() === label)
          .length > 1;
      const row = treeRow(
        node,
        key,
        "↳ " + (label || key) + (duplicate ? " · " + key : ""),
      );
      row.title = key;
      tree.append(row);
    }
  }
  if (focus)
    tree.querySelector("[aria-pressed=true]")?.focus({ preventScroll: true });
  tree.scrollTop = prev;
}
// Compare delivered defaults, ignoring any unsubmitted changes in the picker.
function missingSelections(previous) {
  const prior = document.createElement("template");
  prior.innerHTML = previous.html;
  const menus = new Map(
    Array.from(live.querySelectorAll("select[data-squid-action]"), (menu) => [
      menu.dataset.squidAction,
      new Set(Array.from(menu.options, (o) => o.value)),
    ]),
  );
  const missing = [];
  for (const option of prior.content.querySelectorAll(
    "option[selected]:not([data-squid-prompt])",
  )) {
    const values = menus.get(option.closest("select").dataset.squidAction);
    if (values && !values.has(option.value)) missing.push(option.label);
  }
  return missing;
}
function inspectFrame() {
  if (active?.semantic && !imported && active.scope === current()?.name) {
    const matches = current().actions.filter(
      (k) => target(k, current()) === active.semantic,
    );
    if (matches.length === 1) {
      active.key = matches[0];
      active.path = current().inspection.components.find((c) =>
        Object.hasOwn(c.controls, active.key),
      )?.path;
    }
  }
  if (!imported) {
    sessionStorage.setItem(session + ":active", JSON.stringify(active));
    sessionStorage.setItem("panel", panel);
  }
  showTree();
  const frame = current(),
    model = frame?.inspection;
  if (!model) return;
  const node =
    model.components.find((c) => c.path === active?.path) ||
    model.components[0];
  const key = active?.key;
  const hidden = key && !Object.hasOwn(node?.controls || {}, key);
  $("#path").textContent =
    [node?.name, active?.label || key].filter(Boolean).join(" › ") ||
    "Inspector";
  $("#inspector nav").replaceChildren(
    ...["Summary", "State", "Layout", "Activity", "Performance", "Details"].map(
      (name) =>
        button(
          name,
          () => {
            panel = name;
            inspectFrame();
          },
          name === panel,
        ),
    ),
  );
  report.replaceChildren();
  const title = (t) => report.append(element("h3", t));
  const line = (t, cls = "") => {
    const el = element("p", t);
    el.className = cls;
    report.append(el);
  };
  const code = (t) =>
    report.append(
      element("pre", typeof t === "string" ? t : JSON.stringify(t, null, 2)),
    );
  const more = (label, data) => {
    const section = element("details", "");
    section.append(
      element("summary", label),
      element(
        "pre",
        typeof data === "string" ? data : JSON.stringify(data, null, 2),
      ),
    );
    report.append(section);
  };
  if (hidden) {
    line((active.label || key) + " is hidden in this delivery.");
    const last = frames.findLastIndex(
      (item, i) =>
        i < index() &&
        item.name === active.scope &&
        item.actions?.includes(key),
    );
    if (last >= 0 && !imported) {
      if (frames[last].id === frame.id)
        for (const label of missingSelections(frames[last]))
          line(
            label +
              " was selected at step " +
              last +
              " and is missing from the current options.",
          );
      report.append(button("Inspect step " + last, () => navigate(last)));
    }
  }
  const previous = frames[index() - 1]?.inspection;
  const traces = model.activity.filter(
    (t) => !key || t.kind !== "dispatch" || t.name === key,
  );
  if (panel === "Summary") {
    line("Delivery " + model.generation + " · " + model.condition);
    if (imported)
      line(
        "Read-only capture. Private values and rendered content are withheld.",
      );
    if (frame.elapsed !== undefined)
      line((index() ? "Interaction" : "Ready") + " · " + frame.elapsed + " ms");
    if (node) {
      title("Last redraw");
      for (const text of node.redraw) line(text);
      if (node.loading) line(node.loading);
      if (key && !hidden) {
        title("Control key");
        code(key);
        report.append(
          button("Copy key", () => navigator.clipboard.writeText(key)),
        );
      }
      const source = node.controls[key] || node.source;
      if (source) {
        title(node.controls[key] ? "Handler" : "Component source");
        code(source);
        report.append(
          button("Copy location", () => navigator.clipboard.writeText(source)),
        );
      }
    }
    if (model.layout.length) line(model.layout.at(-1));
  } else if (panel === "State" && node) {
    const old = previous?.components.find(
      (c) => c.path === node.path && c.name === node.name,
    );
    const fields = Object.entries(node.fields);
    const changed = ([k, v]) =>
      old && old.fields[k] !== v && side === "after" && !imported;
    title("Declared fields");
    if (!fields.length) line("No declared fields.");
    for (const pair of fields.sort(
      (a, b) => Number(changed(b)) - Number(changed(a)),
    )) {
      const [k, v] = pair;
      line(k, changed(pair) ? "change" : "");
      code(changed(pair) ? String(old.fields[k] ?? "Unset") + " → " + v : v);
    }
    title("Computed dependencies");
    if (!Object.keys(node.dependencies).length)
      line("No dependencies recorded.");
    for (const [field, sources] of Object.entries(node.dependencies))
      code(field + " ← " + sources.join(", "));
  } else if (panel === "Layout") {
    for (const text of model.layout) line(text);
    for (const [axis, [used, max]] of Object.entries(model.budget)) {
      title(axis.replaceAll("_", " ") + " · " + used + " / " + max);
      const meter = document.createElement("meter");
      meter.max = max;
      meter.value = used;
      report.append(meter);
    }
    if (model.offers.length)
      more(
        "Selected layouts",
        model.offers.map(([path, offer]) => path + " · " + offer).join("\n"),
      );
    if (!imported && cursor === null && !frame.closed) {
      report.append(
        button("Explain layout", () =>
          socket.send(
            JSON.stringify({
              explain: "",
              id: frame.id,
              generation: frame.generation,
            }),
          ),
        ),
      );
      if (key && !hidden)
        report.append(
          button("Explain selection", () =>
            socket.send(
              JSON.stringify({
                explain: key,
                id: frame.id,
                generation: frame.generation,
              }),
            ),
          ),
        );
    }
    if (frame.explanation) code(frame.explanation);
  } else if (panel === "Activity" || panel === "Performance") {
    if (panel === "Performance") {
      line(model.suppressed + " unchanged renders skipped");
      line(
        traces.reduce((n, t) => n + t.writes, 0) +
          " Discord writes in retained traces",
      );
    }
    title("Recent operations · newest first");
    if (!traces.length) line("No operations recorded for this selection.");
    for (const t of traces) {
      more(
        t.name +
          " · " +
          t.milliseconds +
          " ms · " +
          t.outcome +
          (t.delivery ? " · " + t.delivery : ""),
        t.spans.map(([name, time]) => name + " · " + time + " ms").join("\n") ||
          "No spans included.",
      );
    }
  } else {
    if (!imported && cursor === null && !frame.closed) {
      title("Find delivered controls");
      const form = document.createElement("form");
      const search = document.createElement("input");
      const control = actionNodes().find((c) => c.dataset.squidAction === key);
      search.value =
        control?.tagName === "BUTTON"
          ? "Button[label=" + JSON.stringify(control.textContent.trim()) + "]"
          : "Button";
      search.setAttribute("aria-label", "Staged selector");
      const result = element("p", "");
      result.id = "match-result";
      form.onsubmit = (e) => {
        e.preventDefault();
        socket.send(
          JSON.stringify({
            id: frame.id,
            generation: frame.generation,
            selector: search.value,
          }),
        );
      };
      form.append(search, element("button", "Find"), result);
      report.append(form);
    }
    if (!imported) {
      more(
        "Authored elements",
        frame.authored
          .map(
            ([owner, kind, k]) => (owner || "root") + " · " + kind + " · " + k,
          )
          .join("\n"),
      );
      more("Delivered controls", frame.actions);
      more("Discord payload", frame.payload);
    }
    more("Inspection data", model);
  }
}
function render() {
  const frame = current();
  if (!frame) return;
  const historical = cursor !== null || !!imported;
  feedback.textContent = frame.fault || frame.notice || "";
  $("#caption").textContent =
    frame.name +
    " · " +
    (imported
      ? "Imported"
      : historical
        ? "Step " + index() + " · " + side
        : frame.closed
          ? "Closed"
          : "Live");
  $("#live h3").textContent = frame.modal
    ? "Form · " + frame.modal.title
    : frame.child
      ? "Child message"
      : "";
  // Only the local Python renderer supplies HTML. Imports never supply markup.
  if (imported) {
    live.replaceChildren(element("h2", "Captured component tree"));
    for (const node of frame.inspection.components)
      live.append(
        button(
          node.name + " · " + Object.keys(node.controls).length + " controls",
          () => focusNode(node),
        ),
      );
  } else live.innerHTML = frame.html || "";
  if (frame.child && !historical && !frame.closed)
    live.prepend(button("← Parent message", () => send({ dismiss: true })));
  live.inert = false;
  for (const control of live.querySelectorAll("button.squid-button,select")) {
    const key = control.dataset.squidAction;
    control.title = key || control.dataset.routeId || "";
    if (picking && key) {
      control.disabled = false;
      control.onpointerdown = (e) => e.preventDefault();
      control.onclick = (e) => {
        e.preventDefault();
        const node = frame.inspection.components.find((c) =>
          Object.hasOwn(c.controls, key),
        );
        if (node) {
          focusNode(node, key);
          picking = false;
          render();
          $("#tree [aria-pressed=true]")?.scrollIntoView({ block: "nearest" });
        }
      };
    } else if (
      historical ||
      frame.closed ||
      frame.loading ||
      !frame.actions.includes(key) ||
      control.dataset.squidEntity
    ) {
      control.disabled = true;
    } else if (control.tagName === "BUTTON")
      control.onclick = () => send({ action: key });
    else if (control.multiple) {
      const apply = button("Confirm selection", () => choose(control));
      apply.disabled = control.disabled;
      control.after(apply);
    } else control.onchange = () => choose(control);
  }
  if (historical && frame.modal)
    live.append(
      element(
        "pre",
        JSON.stringify(
          frame.modal.components.map((c) => c.label),
          null,
          2,
        ),
      ),
    );
  $("#pick").setAttribute("aria-pressed", picking);
  $("#canvas").classList.toggle("picking", picking);
  $("#before").hidden = !pinned || !!imported;
  $("#pin").textContent = pinned ? "End comparison" : "Compare";
  if (pinned) {
    const refIndex = index() - (side === "before" ? 1 : 0);
    const ref = pinned.frames[refIndex];
    const matches =
      ref &&
      ref.name === frame.name &&
      pinned.actions[refIndex] === (steps[refIndex - 1]?.action ?? null);
    $("#before h3").textContent = matches
      ? pinned.title + " · Step " + refIndex
      : "No matching step";
    $("#before div").innerHTML = matches ? ref.html : "";
  }
  $("#pin").disabled = $("#pick").disabled = !!imported;
  $("#return").disabled = !historical;
  $("#previous").disabled = !index() || !!imported;
  $("#after").disabled = side !== "before" || !!imported;
  $("#resume").disabled = cursor === null || !!imported;
  $("#edit").disabled = $("#pause").disabled =
    !steps[index() - 1] || !!imported;
  $("#advance").disabled = frames.length > steps.length || !!imported;
  $("#pause").textContent =
    breakpoint === index() - 1 ? "Clear breakpoint" : "Breakpoint";
  $("#replay").disabled = $("#save").disabled = !!imported;
  const timeline = $("#timeline");
  timeline.replaceChildren();
  if (!imported) {
    for (let i = 0; i < Math.max(steps.length + 1, frames.length); i++) {
      const item = button(
        (i && breakpoint !== null && i === breakpoint + 1 ? "● " : "") +
          i +
          "  " +
          description(steps[i - 1]),
        () => navigate(i),
        index() === i,
      );
      item.disabled = !frames[i];
      item.append(
        element(
          "small",
          frames[i]?.elapsed !== undefined
            ? frames[i].elapsed + " ms"
            : frames[i]?.name || "Waiting",
        ),
      );
      timeline.append(item);
    }
    timeline
      .querySelector("[aria-pressed=true]")
      ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  inspectFrame();
  highlight();
}
function connect() {
  const old = socket;
  const channel = new WebSocket(
    "ws://" + location.host + "/session" + location.search,
  );
  socket = channel;
  old?.close();
  let failed = false;
  channel.onmessage = ({ data }) => {
    if (socket !== channel) return;
    const incoming = JSON.parse(data);
    if (incoming.choices) {
      for (const [name, choices] of Object.entries(incoming.choices)) {
        const select = settings.elements[name];
        select.replaceChildren(
          ...choices.map((choice) => new Option(choice, choice)),
        );
        select.value = incoming.selected[name];
      }
      const { screen, scenario } = incoming.selected;
      latestScreen = screen;
      $("#file-option").hidden = screen !== "DraftEditorScreen";
      $("#delay-option").hidden = $("#fail-option").hidden =
        screen !== "ImpactScreen" || scenario !== "Two records";
      return;
    }
    if (incoming.error) {
      failed = true;
      feedback.textContent = incoming.error;
      live.inert = true;
      pending = null;
      return;
    }
    if (incoming.matches) {
      if (cursor !== null || imported) return;
      const result = $("#match-result");
      if (result) {
        result.textContent =
          incoming.problem ||
          [
            incoming.matchCount === 1
              ? "1 match"
              : incoming.matchCount + " matches",
            ...incoming.matches,
          ].join(" · ");
        highlight(incoming.matches);
      }
      return;
    }
    if (incoming.explanation !== undefined) {
      latest().explanation = incoming.explanation;
      inspectFrame();
      return;
    }
    if (incoming.loading) {
      live.innerHTML = incoming.html;
      live.inert = true;
      feedback.textContent = "Loading…";
      return;
    }
    if (incoming.accepted === false) {
      stop(incoming.reason);
      return;
    }
    if (incoming.closed)
      Object.assign(incoming, {
        ...latest(),
        ...incoming,
        closed: true,
        notice: "Screen closed. Inspect its last delivery or restart.",
      });
    if (pending && incoming.accepted) {
      if (!pending.replaying) {
        sessionStorage.removeItem(session + ":draft");
        steps = steps.slice(0, frames.length - 1);
        steps.push(pending.step);
        goal = steps.length;
        remember();
      }
      pending = null;
      frames.push(incoming);
    } else if (!frames.length) frames.push(incoming);
    else {
      frames[frames.length - 1] = incoming;
      if (pending || cursor !== null || imported) return;
    }
    if (incoming.fault) {
      stopped = true;
      goal = frames.length - 1;
      render();
      return;
    }
    if (incoming.closed && frames.length <= goal) {
      stop("The screen closed before the next action.");
      return;
    }
    progress();
  };
  channel.onclose = async ({ code }) => {
    if (socket !== channel) return;
    pending = null;
    live.inert = true;
    if (code === 1012) {
      dialog.close();
      feedback.textContent = "Source changed. Restoring your steps…";
      for (let i = 0; i < 60; i++) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        try {
          if ((await fetch("/", { method: "HEAD", cache: "no-store" })).ok)
            return location.reload();
        } catch {}
      }
    }
    if (!failed && !latest()?.closed)
      feedback.textContent = "Preview disconnected. Restart to reconnect.";
  };
}
$("#filter").oninput = showTree;
$("#pick").onclick = () => {
  picking = !picking;
  render();
};
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && picking) {
    picking = false;
    render();
  }
});
function pin() {
  pinned = {
    frames: frames.map(({ name, html }) => ({ name, html })),
    actions: frames.map((_, i) => steps[i - 1]?.action ?? null),
    title: settings.elements.scenario.value,
  };
  try {
    sessionStorage.setItem("comparison", JSON.stringify(pinned));
  } catch {
    sessionStorage.removeItem("comparison");
  }
}
$("#pin").onclick = () => {
  if (pinned) {
    pinned = null;
    sessionStorage.removeItem("comparison");
  } else pin();
  render();
};
$("#restart").onclick = () => {
  steps = [];
  sessionStorage.removeItem(session + ":draft");
  remember();
  breakpoint = null;
  active = null;
  replay(0);
};
$("#return").onclick = () => navigate(null);
$("#previous").onclick = () => navigate(index(), "before");
$("#after").onclick = () => navigate(index());
$("#resume").onclick = () => {
  if (!pinned) pin();
  replay(index() - (side === "before" ? 1 : 0));
};
$("#edit").onclick = () => edit(index() - 1);
$("#pause").onclick = () => {
  breakpoint = breakpoint === index() - 1 ? null : index() - 1;
  render();
};
$("#replay").onclick = () => {
  if (stopped && failure === null && cursor === null) {
    stopped = false;
    breakpoint = null;
    progress();
  } else replay(steps.length);
};
$("#advance").onclick = () => {
  stopped = false;
  breakpoint = null;
  cursor = null;
  goal = frames.length;
  progress();
};
function changeScenario(query, path) {
  sessionStorage.setItem("squid-preview:" + query, JSON.stringify(path));
  location.search = query;
}
const params = new URLSearchParams(location.search);
for (const el of settings.querySelectorAll("input")) {
  if (el.type === "checkbox") el.checked = params.has(el.name);
  else if (params.has(el.name)) el.value = params.get(el.name);
}
settings.onchange = (e) => {
  if (e.target.tagName === "SELECT") settings.requestSubmit();
};
settings.onsubmit = (e) => {
  e.preventDefault();
  const q = new URLSearchParams(new FormData(settings));
  const changed = settings.elements.screen.value !== latestScreen;
  if (changed) q.delete("scenario");
  changeScenario("?" + q, changed ? [] : steps);
};
let latestScreen = params.get("screen") || "DraftEditorScreen";
settings.onreset = (e) => {
  e.preventDefault();
  const q = new URLSearchParams(location.search);
  for (const el of settings.querySelectorAll("input")) q.delete(el.name);
  changeScenario("?" + q, steps);
};
$("#save").onclick = () => {
  const link = document.createElement("a");
  const query = new URLSearchParams(new FormData(settings));
  const data = { format: "squid-recording/1", query: query.toString(), steps };
  link.href = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
  );
  link.download = "squid-recording.json";
  link.click();
  URL.revokeObjectURL(link.href);
};
$("#import").onclick = () => $("#upload").click();
$("#upload").onchange = async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  try {
    if (file.size > 4000000) throw Error("Choose a capture smaller than 4 MB.");
    const data = JSON.parse(await file.text());
    if (data.format === "squid-recording/1") {
      validate(data.steps);
      if (
        window.confirm(
          "Replay " +
            data.steps.length +
            " steps against fresh local fixtures?",
        )
      )
        changeScenario("?" + new URLSearchParams(data.query), data.steps);
    } else if (
      data.format === "squid-inspection/1" &&
      Array.isArray(data.components)
    ) {
      imported = { name: "Inspection", inspection: data };
      active = null;
      panel = "Summary";
      render();
    } else throw Error("Unknown DevTools file format.");
  } catch (error) {
    imported = null;
    feedback.textContent = error.message;
  } finally {
    e.target.value = "";
  }
};
connect();
