import { getLocalTimeZone, today } from "@internationalized/date";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import userEvent from "@testing-library/user-event";
import { createRawSnippet } from "svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
import CodeEntry from "@/ui/forms/CodeEntry.svelte";
import Combobox from "@/ui/forms/Combobox.svelte";
import DateField from "@/ui/forms/DateField.svelte";
import DateRangeField from "@/ui/forms/DateRangeField.svelte";
import ErrorSummary from "@/ui/forms/ErrorSummary.svelte";
import FileDrop from "@/ui/forms/FileDrop.svelte";
import FormActions from "@/ui/forms/FormActions.svelte";
import RangeField from "@/ui/forms/RangeField.svelte";
import SaveStatus from "@/ui/feedback/SaveStatus.svelte";
import SelectField from "@/ui/forms/SelectField.svelte";
import Switch from "@/ui/forms/Switch.svelte";
import TextareaField from "@/ui/forms/TextareaField.svelte";
import TextField from "@/ui/forms/TextField.svelte";
import TimeField from "@/ui/forms/TimeField.svelte";
import UnitField from "@/ui/forms/UnitField.svelte";
import ListHarness from "./fixtures/ListFieldHarness.svelte";

afterEach(() => {
  vi.useRealTimers();
});

const snippet = (html: string) => createRawSnippet(() => ({ render: () => html }));

describe("text fields", () => {
  it("shows errors as described text, not alerts", () => {
    render(TextField, { label: "Title", error: "Enter a title.", hint: "Shown on the card." });
    const input = screen.getByRole("textbox", { name: "Title" });
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("Shown on the card. Enter a title.");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps a hidden label as the name and describes the input with its unit", () => {
    render(TextField, { label: "Width", labelVisibility: "hidden", suffix: "blocks" });
    expect(screen.getByRole("textbox", { name: "Width" })).toHaveAccessibleDescription("blocks");
  });

  it("clears through its button, fires input, and returns focus", async () => {
    const user = userEvent.setup();
    const oninput = vi.fn();
    render(TextField, {
      label: "Search",
      value: "door",
      clearable: true,
      clearLabel: "Clear search",
      oninput,
    });
    await user.click(screen.getByRole("button", { name: "Clear search" }));
    const input = screen.getByRole("textbox", { name: "Search" });
    expect(input).toHaveValue("");
    expect(input).toHaveFocus();
    expect(oninput).toHaveBeenCalledOnce();
    expect(screen.queryByRole("button", { name: "Clear search" })).not.toBeInTheDocument();
  });

  it("announces the count only near the limit", async () => {
    const user = userEvent.setup();
    render(TextareaField, { label: "Notes", maxlength: 10, counter: true });
    const status = screen.getByRole("status");
    await user.type(screen.getByRole("textbox", { name: "Notes" }), "12345678");
    expect(status).toHaveTextContent(/^$/);
    await user.keyboard("9");
    expect(status).toHaveTextContent("9/10");
  });

  it("puts help behind a button that never joins the field's name", () => {
    const help = { text: "Whoever designed it.", label: "About creator" };
    render(TextField, { label: "Creator", help });
    expect(screen.getByRole("textbox", { name: "Creator" })).not.toHaveAccessibleDescription();
    const button = screen.getByRole("button", { name: "About creator" });
    const panel = button.nextElementSibling as HTMLElement;
    expect(button).toHaveAttribute("popovertarget", panel.id);
    expect(panel).toHaveAttribute("popover", "auto");
    expect(panel).toHaveTextContent(help.text);
  });

  it("names a fieldset by its legend's label without the help button", () => {
    render(ChoiceGroup, {
      name: "creator",
      label: "Creator",
      help: { text: "Credited by the holder.", label: "About creator" },
      options: [{ value: "1", label: "Kiyo" }],
    });
    expect(screen.getByRole("group", { name: "Creator" })).toContainElement(
      screen.getByRole("button", { name: "About creator" }),
    );
  });

  it("renders select options after a placeholder", () => {
    render(SelectField, {
      label: "Category",
      placeholder: "Choose",
      options: [{ value: "door", label: "Door" }],
    });
    const select = screen.getByRole("combobox", { name: "Category" });
    expect(
      within(select)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Choose", "Door"]);
  });
});

describe("Switch", () => {
  it("toggles, and ignores clicks while pending", async () => {
    const user = userEvent.setup();
    const { rerender } = render(Switch, { label: "Hide profile" });
    const control = screen.getByRole("switch", { name: "Hide profile" });
    await user.click(control);
    expect(control).toBeChecked();
    await rerender({ label: "Hide profile", pending: true });
    await user.click(control);
    expect(control).toBeChecked();
    expect(control).toHaveAttribute("aria-busy", "true");
  });
});

describe("ChoiceGroup", () => {
  const options = [
    { value: "flush", label: "Flush", description: "No visible gaps." },
    { value: "silent", label: "Silent" },
    { value: "seamless", label: "Seamless" },
  ];

  it("names the group and describes each option", () => {
    render(ChoiceGroup, { label: "Edition", name: "edition", options, error: "Choose one." });
    const group = screen.getByRole("group", { name: "Edition" });
    expect(group).toHaveAccessibleDescription("Choose one.");
    expect(within(group).getByRole("radio", { name: "Flush" })).toHaveAccessibleDescription(
      "No visible gaps.",
    );
  });

  it("keeps checkbox values in option order", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    render(ChoiceGroup, { type: "checkbox", label: "Features", name: "f", options, onchange });
    await user.click(screen.getByRole("checkbox", { name: "Seamless" }));
    await user.click(screen.getByRole("checkbox", { name: "Flush" }));
    expect(onchange).toHaveBeenLastCalledWith(["flush", "seamless"]);
    await user.click(screen.getByRole("checkbox", { name: "Flush" }));
    expect(onchange).toHaveBeenLastCalledWith(["seamless"]);
  });

  const many = ["Alice", "Bob", "Carol", "Dan", "Erin", "Frank", "Grace", "Heidi", "Ivan"];
  const search = { label: "Search creators", empty: "Nothing matches" };

  it("narrows a long list by label but keeps picks shown", async () => {
    const user = userEvent.setup();
    render(ChoiceGroup, {
      type: "checkbox",
      label: "Creator",
      name: "creator",
      options: many.map((name) => ({ value: name, label: name })),
      value: ["Alice", "Ivan"],
      search,
    });
    await user.type(screen.getByRole("searchbox", { name: "Search creators" }), "ra");
    expect(screen.getAllByRole("checkbox").map((box) => box.getAttribute("value"))).toEqual([
      "Alice",
      "Frank",
      "Grace",
      "Ivan",
    ]);
    await user.type(screen.getByRole("searchbox", { name: "Search creators" }), "zz");
    expect(screen.queryByText("Nothing matches")).toBeNull();
  });

  it("picks the first match on Enter instead of submitting", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    const submit = vi.fn((event: Event) => event.preventDefault());
    const form = document.body.appendChild(document.createElement("form"));
    form.addEventListener("submit", submit);
    render(ChoiceGroup, {
      target: form,
      props: {
        label: "Creator",
        name: "creator",
        options: many.map((name) => ({ value: name, label: name })),
        search,
        onchange,
      },
    });
    await user.type(screen.getByRole("searchbox", { name: "Search creators" }), "ra{Enter}");
    expect(onchange).toHaveBeenLastCalledWith("Frank");
    expect(screen.getByRole("radio", { name: "Frank" })).toBeChecked();
    expect(submit).not.toHaveBeenCalled();
  });

  it("ticks the first match on Enter and clears the search for the next", async () => {
    const user = userEvent.setup();
    render(ChoiceGroup, {
      type: "checkbox",
      label: "Creator",
      name: "creator",
      options: many.map((name) => ({ value: name, label: name })),
      search,
    });
    const box = screen.getByRole("searchbox", { name: "Search creators" });
    await user.type(box, "ra{Enter}");
    expect(screen.getByRole("checkbox", { name: "Frank" })).toBeChecked();
    expect(box).toHaveValue("");
    await user.type(box, "ra{Enter}");
    expect(screen.getByRole("checkbox", { name: "Grace" })).toBeChecked();
  });

  it("lists grouped options under their heading", () => {
    render(ChoiceGroup, {
      type: "checkbox",
      label: "Restrictions",
      name: "restriction",
      options: [
        { value: "flush", label: "Flush", group: "Wiring placement" },
        { value: "no-observers", label: "No Observers", group: "Components" },
      ],
    });
    expect(
      within(screen.getByRole("group", { name: "Components" })).getByRole("checkbox"),
    ).toHaveAccessibleName("No Observers");
  });
});

describe("RangeField", () => {
  it("labels both bounds inside one named group", () => {
    render(RangeField, {
      label: "Width",
      separator: "to",
      min: { name: "min", value: "3", label: "Minimum width" },
      max: { name: "max", value: "", label: "Maximum width" },
    });
    const group = screen.getByRole("group", { name: "Width" });
    expect(within(group).getByRole("textbox", { name: "Minimum width" })).toHaveValue("3");
    expect(within(group).getByRole("textbox", { name: "Maximum width" })).toHaveValue("");
  });
});

describe("UnitField", () => {
  const units = [
    { id: "gt", label: "gt", factor: 1 },
    { id: "s", label: "s", factor: 20 },
  ];

  it("keeps the canonical value and shows conversions as the unit changes", async () => {
    const user = userEvent.setup();
    render(UnitField, {
      label: "Delay",
      name: "delay",
      unitName: "unit",
      units,
      labels: { unit: "Unit" },
      value: 25,
    });
    const input = screen.getByRole("textbox", { name: "Delay" });
    expect(input).toHaveAccessibleDescription("= 1.25 s");
    await user.selectOptions(screen.getByRole("combobox", { name: "Unit" }), "s");
    expect(input).toHaveValue("1.25");
    expect(input).toHaveAccessibleDescription("= 25 gt");
    await user.clear(input);
    await user.type(input, "0,5");
    expect(input).toHaveAccessibleDescription("= 10 gt");
  });
});

describe("CodeEntry", () => {
  it("groups a pasted code, strips separators and submits when complete", async () => {
    const user = userEvent.setup();
    const form = document.createElement("form");
    const submit = vi.fn((event: Event) => event.preventDefault());
    form.addEventListener("submit", submit);
    document.body.append(form);
    try {
      render(CodeEntry, {
        target: form,
        props: { label: "Code", name: "code", length: 8, groups: [4, 4], autoSubmit: true },
      });
      const input = screen.getByRole("textbox", { name: "Code" });
      expect(input).toHaveAttribute("autocomplete", "one-time-code");
      await user.click(input);
      await user.paste("ab cd-ef");
      expect(input).toHaveValue("ABCD-EF");
      expect(submit).not.toHaveBeenCalled();
      await user.paste("g!h9");
      expect(input).toHaveValue("ABCD-EFGH");
      await waitFor(() => expect(submit).toHaveBeenCalledOnce());
    } finally {
      form.remove();
    }
  });
});

describe("ErrorSummary", () => {
  it("focuses the first invalid field and lets links focus later fields", async () => {
    const user = userEvent.setup();
    const field = document.createElement("input");
    field.id = "title";
    const width = document.createElement("input");
    width.id = "width";
    document.body.append(field, width);
    try {
      render(ErrorSummary, {
        title: "Fix 3 problems",
        errors: [
          { fieldId: "title", message: "Enter a title." },
          { fieldId: "title", message: "Use a descriptive title." },
          { fieldId: "width", message: "Enter a width." },
        ],
      });
      const summary = screen.getByRole("alert", { name: "Fix 3 problems" });
      expect(field).toHaveFocus();
      expect(within(summary).getAllByRole("link")).toHaveLength(3);
      await user.click(within(summary).getByRole("link", { name: "Enter a width." }));
      expect(width).toHaveFocus();
    } finally {
      field.remove();
      width.remove();
    }
  });

  it("renders nothing without errors", () => {
    render(ErrorSummary, { title: "Problems", errors: [] });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("FormActions", () => {
  it("puts the primary action last in reading order on wide screens", () => {
    render(FormActions, {
      note: "Publishing is final",
      primary: snippet("<button>Publish</button>"),
      secondary: snippet("<button>Save draft</button>"),
      destructive: snippet("<button>Discard</button>"),
    });
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Discard",
      "Save draft",
      "Publish",
    ]);
    expect(screen.getByText("Publishing is final")).toBeInTheDocument();
  });
});

describe("SaveStatus", () => {
  const labels = {
    idle: "Idle",
    dirty: "Unsaved",
    saving: "Saving",
    saved: "Saved",
    offline: "Offline",
    error: "Failed",
    conflict: "Conflict",
    retry: "Retry",
  };

  it("announces arrivals at saved or error at most every 5 seconds", async () => {
    vi.useFakeTimers();
    const onRetry = vi.fn();
    const { rerender } = render(SaveStatus, { state: "saving", labels, onRetry });
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent(/^$/);
    await rerender({ state: "saved", labels, onRetry });
    expect(status).toHaveTextContent("Saved");
    await rerender({ state: "error", labels, onRetry });
    expect(status).toHaveTextContent("Saved");
    await vi.advanceTimersByTimeAsync(5000);
    expect(status).toHaveTextContent("Failed");
    await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });
});

describe("FileDrop", () => {
  const labels = { drop: "Drop here", browse: "Browse" };
  const schematic = new File(["x"], "door.litematic");
  const image = new File(["x"], "door.png", { type: "image/png" });

  it("passes chosen files and lets the same file be chosen again", async () => {
    const user = userEvent.setup();
    const onFiles = vi.fn();
    render(FileDrop, { label: "Schematic", labels, onFiles });
    const input = screen.getByLabelText<HTMLInputElement>("Schematic");
    await user.upload(input, schematic);
    expect(onFiles).toHaveBeenCalledWith([schematic], []);
    expect(input.value).toBe("");
  });

  it("filters dropped files by type and size", async () => {
    const onFiles = vi.fn();
    render(FileDrop, {
      label: "Schematics",
      labels,
      accept: ".litematic",
      multiple: true,
      maxBytes: 10,
      onFiles,
    });
    const zone = screen.getByText("Drop here");
    await fireEvent.drop(zone, { dataTransfer: { files: [schematic, image] } });
    expect(onFiles).toHaveBeenCalledWith([schematic], [image]);
  });
});

describe("Combobox", () => {
  const labels = {
    toggle: "Show options",
    noResults: "No matches",
    loading: "Loading",
    error: "Unavailable",
    remove: (label: string) => `Remove ${label}`,
    create: (text: string) => `Add ${text}`,
  };
  const options = ["1.20", "1.21", "1.21.4"].map((value) => ({ value, label: value }));

  it("filters options by typing and chooses with the keyboard", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    render(Combobox, { label: "Version", name: "version", options, labels, onchange });
    const input = screen.getByRole("combobox", { name: "Version" });
    await user.type(input, "21.");
    expect(await screen.findAllByRole("option", { hidden: true })).toHaveLength(1);
    await user.keyboard("{ArrowDown}{Enter}");
    expect(onchange).toHaveBeenLastCalledWith("1.21.4");
    await waitFor(() => expect(input).toHaveValue("1.21.4"));
  });

  it("opens its list on a click but not when tabbed into", async () => {
    const user = userEvent.setup();
    render(Combobox, { label: "Version", name: "version", options, labels });
    const input = screen.getByRole("combobox", { name: "Version" });
    await user.tab();
    expect(input).toHaveFocus();
    expect(input).toHaveAttribute("aria-expanded", "false");
    await user.click(input);
    expect(input).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findAllByRole("option", { hidden: true })).toHaveLength(3);
  });

  it("shows chosen values as removable chips and offers to add new ones", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    render(Combobox, {
      label: "Tags",
      name: "tags",
      options: [{ value: "flush", label: "Flush" }],
      value: ["flush"],
      multiple: true,
      allowCreate: true,
      labels,
      onchange,
    });
    const input = screen.getByRole("combobox", { name: "Tags" });
    await user.type(input, "tiny");
    await user.click(await screen.findByText("Add tiny"));
    expect(onchange).toHaveBeenLastCalledWith(["flush", "tiny"]);
    expect(await screen.findByRole("button", { name: "Remove tiny" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remove Flush" }));
    expect(onchange).toHaveBeenLastCalledWith(["tiny"]);
    await user.click(input);
    await user.keyboard("{Backspace}");
    expect(onchange).toHaveBeenLastCalledWith([]);
  });

  it("keeps the input empty after picking a tag from the list", async () => {
    const user = userEvent.setup();
    render(Combobox, { label: "Tags", name: "tags", options, multiple: true, labels });
    const input = screen.getByRole("combobox", { name: "Tags" });
    // A click opens the list with the first option highlighted.
    await user.click(input);
    expect(await screen.findAllByRole("option", { hidden: true })).toHaveLength(3);
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("button", { name: "Remove 1.20" })).toBeInTheDocument();
    expect(input).toHaveValue("");
  });

  it("loads options from the server and aborts stale requests", async () => {
    const user = userEvent.setup();
    const signals: AbortSignal[] = [];
    const load = vi.fn((query: string, signal: AbortSignal) => {
      signals.push(signal);
      return Promise.resolve([{ value: "b1", label: `Copper ${query}` }]);
    });
    render(Combobox, { label: "Build", name: "build", load, labels, debounceMs: 0 });
    const input = screen.getByRole("combobox", { name: "Build" });
    await user.type(input, "ab");
    expect(await screen.findByText("Copper ab")).toBeInTheDocument();
    expect(signals.slice(0, -1).every((signal) => signal.aborted)).toBe(true);
  });
});

describe("ListField", () => {
  it("moves focus to a new row, and after removal to the next row or the add button", async () => {
    const user = userEvent.setup();
    render(ListHarness);
    await user.click(screen.getByRole("button", { name: "Add link" }));
    const second = screen.getByRole("group", { name: "Link 2" });
    expect(within(second).getByRole("textbox")).toHaveFocus();

    await user.click(screen.getByRole("button", { name: "Remove Link 1" }));
    expect(screen.getByRole("status")).toHaveTextContent("Link 1 removed");
    expect(
      within(screen.getByRole("group", { name: "Link 1" })).getByRole("textbox"),
    ).toHaveFocus();

    await user.click(screen.getByRole("button", { name: "Remove Link 1" }));
    expect(screen.getByRole("button", { name: "Add link" })).toHaveFocus();
  });

  it("reorders rows and keeps focus on the move control", async () => {
    const user = userEvent.setup();
    render(ListHarness, { initial: ["a.example", "b.example"] });
    await user.click(screen.getByRole("button", { name: "Move Link 1 down" }));
    const textboxes = screen.getAllByRole("textbox");
    expect(textboxes.map((box) => (box as HTMLInputElement).value)).toEqual([
      "b.example",
      "a.example",
    ]);
    expect(screen.getByRole("button", { name: "Move Link 2 up" })).toHaveFocus();
  });
});

describe("date fields", () => {
  const labels = {
    segments: {
      year: "Year",
      month: "Month",
      day: "Day",
      hour: "Hour",
      minute: "Minute",
      dayPeriod: "AM or PM",
      empty: "Not set",
    },
    clear: "Clear",
    calendar: "Choose date",
    previousMonth: "Previous month",
    nextMonth: "Next month",
    today: "Today",
  };
  const paste = (target: HTMLElement, text: string) => {
    const event = new Event("paste", { bubbles: true, cancelable: true });
    Object.assign(event, { clipboardData: { getData: () => text } });
    target.dispatchEvent(event);
    return event;
  };
  const hidden = (container: HTMLElement, name: string) =>
    container.querySelector<HTMLInputElement>(`input[type="hidden"][name="${name}"]`);

  it("names segments in the caller's language and submits typed dates as ISO text", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    const { container } = render(DateField, {
      label: "Built on",
      name: "built",
      hint: "When the build was finished.",
      error: "Enter a date.",
      labels,
      onchange,
    });
    const group = await screen.findByRole("group", { name: "Built on" });
    const month = within(group).getByRole("spinbutton", { name: "Month" });
    expect(month).toHaveAttribute("aria-valuetext", "Not set");
    expect(month).toHaveAccessibleDescription("When the build was finished. Enter a date.");
    expect(month).toHaveAttribute("aria-invalid", "true");
    await user.click(month);
    await user.keyboard("03052024");
    expect(onchange).toHaveBeenLastCalledWith("2024-03-05");
    expect(hidden(container, "built")).toHaveValue("2024-03-05");
  });

  it("picks a day from the calendar", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    render(DateField, { label: "Built on", name: "built", value: "2024-03-05", labels, onchange });
    await user.click(await screen.findByRole("button", { name: "Choose date" }));
    // jsdom has no layout, so the floating calendar counts as hidden and its buttons have no
    // computed name. Their aria-label still shows the localized names replaced bits-ui's.
    await user.click(await screen.findByLabelText("Next month"));
    await user.click(
      screen.getByText("12", { selector: "[data-bits-day]:not([data-outside-month])" }),
    );
    expect(onchange).toHaveBeenLastCalledWith("2024-04-12");
  });

  it("jumps to a month and year, and picks today", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    render(DateField, { label: "Built on", name: "built", value: "2024-03-05", labels, onchange });
    await user.click(await screen.findByRole("button", { name: "Choose date" }));
    await user.selectOptions(await screen.findByLabelText("Year", { selector: "select" }), "2015");
    await user.selectOptions(screen.getByLabelText("Month", { selector: "select" }), "7");
    await user.click(
      screen.getByText("9", { selector: "[data-bits-day]:not([data-outside-month])" }),
    );
    expect(onchange).toHaveBeenLastCalledWith("2015-07-09");

    await user.click(screen.getByRole("button", { name: "Choose date" }));
    await user.click(await screen.findByText("Today"));
    expect(onchange).toHaveBeenLastCalledWith(today(getLocalTimeZone()).toString());
  });

  it("disables today outside the allowed dates", async () => {
    const user = userEvent.setup();
    render(DateField, { label: "Built on", name: "built", max: "2001-01-01", labels });
    await user.click(await screen.findByRole("button", { name: "Choose date" }));
    expect(await screen.findByText("Today")).toBeDisabled();
  });

  it("clears the value and reads pasted ISO text", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    const { container } = render(DateField, {
      label: "Voting closes",
      name: "closes",
      time: true,
      value: "2024-03-05T09:30",
      labels,
      onchange,
    });
    await user.click(await screen.findByRole("button", { name: "Clear" }));
    expect(onchange).toHaveBeenLastCalledWith("");
    expect(hidden(container, "closes")).toHaveValue("");
    expect(screen.queryByRole("button", { name: "Clear" })).toBeNull();

    const group = screen.getByRole("group", { name: "Voting closes" });
    const day = within(group).getByRole("spinbutton", { name: "Day" });
    expect(paste(day, " 2025-12-24 18:30 ").defaultPrevented).toBe(true);
    await waitFor(() => expect(onchange).toHaveBeenLastCalledWith("2025-12-24T18:30"));
    paste(day, "not a date");
    expect(onchange).toHaveBeenCalledTimes(2);
    expect(day).toHaveTextContent("24");
  });

  it("submits a date and time as wall-clock text beside its time zone", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    render(DateField, {
      label: "Voting closes",
      name: "closes",
      time: true,
      timeZone: "Europe/Berlin",
      value: "2024-03-05T09:30",
      labels,
      onchange,
    });
    const group = await screen.findByRole("group", { name: "Voting closes" });
    const hour = within(group).getByRole("spinbutton", { name: "Hour" });
    expect(hour).toHaveAccessibleDescription("Europe/Berlin");
    await user.click(hour);
    await user.keyboard("{ArrowUp}");
    expect(onchange).toHaveBeenLastCalledWith("2024-03-05T10:30");
  });

  it("submits a time of day as HH:mm", async () => {
    const user = userEvent.setup();
    const onchange = vi.fn();
    const { container } = render(TimeField, {
      label: "Event starts",
      name: "starts",
      value: "18:05",
      labels,
      onchange,
    });
    const group = await screen.findByRole("group", { name: "Event starts" });
    await user.click(within(group).getByRole("spinbutton", { name: "Minute" }));
    await user.keyboard("{ArrowDown}");
    expect(onchange).toHaveBeenLastCalledWith("18:04");
    expect(hidden(container, "starts")).toHaveValue("18:04");
    paste(within(group).getByRole("spinbutton", { name: "Hour" }), "07:45");
    await waitFor(() => expect(onchange).toHaveBeenLastCalledWith("07:45"));
    await user.click(screen.getByRole("button", { name: "Clear" }));
    expect(hidden(container, "starts")).toHaveValue("");
  });

  describe("DateRangeField", () => {
    const renderRange = (from = "", until = "") =>
      render(DateRangeField, {
        label: "Submitted",
        separator: "to",
        start: { name: "from", value: from, label: "From" },
        end: { name: "until", value: until, label: "Until" },
        labels,
      });
    const day = (date: string) => {
      const found = document.querySelector<HTMLElement>(`[data-bits-day][data-value="${date}"]`);
      if (found === null) throw new Error(`The calendar shows no ${date}.`);
      return found;
    };

    it("picks a span from one calendar and shades the days between", async () => {
      const user = userEvent.setup();
      const { container } = renderRange("2024-03-01");
      await user.click(await screen.findByRole("button", { name: "Choose date" }));
      // The start is set, so one click ends the span and closes the calendar.
      await user.click(await waitFor(() => day("2024-03-10")));
      expect(hidden(container, "from")).toHaveValue("2024-03-01");
      expect(hidden(container, "until")).toHaveValue("2024-03-10");
      await user.click(screen.getByRole("button", { name: "Choose date" }));
      await waitFor(() => expect(day("2024-03-05")).toHaveAttribute("data-range-middle"));

      // In a full span, a click starts a new one; picking backwards still orders the ends.
      await user.click(day("2024-03-20"));
      await user.click(day("2024-03-15"));
      expect(hidden(container, "from")).toHaveValue("2024-03-15");
      expect(hidden(container, "until")).toHaveValue("2024-03-20");
    });

    it("names each end after the field and types an open span", async () => {
      const user = userEvent.setup();
      const { container } = renderRange();
      const until = await within(
        await screen.findByRole("group", { name: "Submitted" }),
      ).findByRole("group", { name: "Until" });
      await user.click(within(until).getByRole("spinbutton", { name: "Month" }));
      await user.keyboard("03052024");
      expect(hidden(container, "until")).toHaveValue("2024-03-05");
      expect(hidden(container, "from")).toHaveValue("");
    });

    it("shows a pasted end with no start, and clears both ends", async () => {
      const user = userEvent.setup();
      const { container } = renderRange();
      const until = await within(
        await screen.findByRole("group", { name: "Submitted" }),
      ).findByRole("group", { name: "Until" });
      paste(within(until).getByRole("spinbutton", { name: "Day" }), "2024-03-05");
      await waitFor(() => expect(hidden(container, "until")).toHaveValue("2024-03-05"));
      const pasted = screen.getByRole("group", { name: "Until" });
      expect(within(pasted).getByRole("spinbutton", { name: "Day" })).toHaveTextContent("05");

      await user.click(screen.getByRole("button", { name: "Clear" }));
      expect(hidden(container, "until")).toHaveValue("");
      expect(screen.queryByRole("button", { name: "Clear" })).toBeNull();
    });
  });
});
