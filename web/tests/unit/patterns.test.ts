import { fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import ConfirmDialog from "@/ui/patterns/ConfirmDialog.svelte";
import FlashNotice from "@/ui/patterns/FlashNotice.svelte";
import NavBar from "@/ui/patterns/NavBar.svelte";
import OneTimeSecret from "@/ui/patterns/OneTimeSecret.svelte";
import RelatedLinks from "@/ui/patterns/RelatedLinks.svelte";
import ResultsView from "@/ui/patterns/ResultsView.svelte";
import SearchBox from "@/ui/patterns/SearchBox.svelte";
import StepFlow from "@/ui/patterns/StepFlow.svelte";
import { PAGE_SWAP } from "@/ui/lib/page-swap";
import FilterBarHarness from "./fixtures/FilterBarHarness.svelte";
import MediaHarness from "./fixtures/MediaHarness.svelte";

// FilterBar applies changes through swapPage, which would fetch the page.
const swap = vi.hoisted(() => vi.fn<(url: URL, mode: string) => Promise<void>>());
vi.mock(import("@/ui/lib/page-swap"), async (original) => ({
  ...(await original()),
  swapPage: swap,
}));

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("NavBar", () => {
  it("collapses its links behind a button that controls the same list", () => {
    render(NavBar, {
      label: "Main navigation",
      menuLabel: "Menu",
      home: { label: "Home", href: "/" },
      links: [
        { label: "Builds", href: "/builds", current: true },
        { label: "Records", href: "/records" },
      ],
    });
    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    const list = within(nav).getByRole("list", { hidden: true });
    const menu = within(nav).getByRole("button", { name: "Menu" });
    const panel = document.getElementById(menu.getAttribute("popovertarget") ?? "");
    expect(panel).toHaveAttribute("popover", "auto");
    expect(panel).toContainElement(list);
    expect(within(list).getByRole("link", { name: "Builds", hidden: true })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });
});

describe("FilterBar", () => {
  const toggle = (element: Element, newState: "open" | "closed") =>
    element.dispatchEvent(Object.assign(new Event("toggle"), { newState }));
  const panelOf = (name: string) => {
    const panel = document.querySelector(`[popover][aria-label="${name}"]`);
    if (panel === null) throw new Error(`No ${name} panel`);
    return panel as HTMLElement;
  };

  afterEach(() => swap.mockReset());

  it("applies a one-question panel's answer at once and closes it, without an Apply button", async () => {
    const hide = vi.fn();
    HTMLElement.prototype.hidePopover = hide;
    render(FilterBarHarness, { onswap: vi.fn() });
    const panel = panelOf("Door type");
    toggle(panel, "open");

    expect(screen.queryByRole("button", { name: "Apply", hidden: true })).toBeNull();
    await fireEvent.click(within(panel).getByRole("radio", { name: "Door", hidden: true }));
    expect(swap).toHaveBeenCalledExactlyOnceWith(
      new URL("/records?view=grid&door_type=Door", location.href),
      "push",
    );
    expect(hide).toHaveBeenCalledOnce();
  });

  it("keeps a panel of several picks open and records its changes as one history entry", async () => {
    const hide = vi.fn();
    HTMLElement.prototype.hidePopover = hide;
    render(FilterBarHarness, { onswap: vi.fn() });
    const panel = panelOf("Pattern");
    toggle(panel, "open");

    await fireEvent.click(within(panel).getByRole("checkbox", { name: "Regular", hidden: true }));
    await fireEvent.click(within(panel).getByRole("checkbox", { name: "Funnel", hidden: true }));
    expect(swap.mock.calls.map(([url, mode]) => [url.href, mode])).toEqual([
      [new URL("/records?pattern=regular", location.href).href, "push"],
      [new URL("/records?pattern=regular&pattern=funnel", location.href).href, "replace"],
    ]);
    expect(hide).not.toHaveBeenCalled();

    // Reopening starts a new entry.
    toggle(panel, "closed");
    toggle(panel, "open");
    await fireEvent.click(within(panel).getByRole("checkbox", { name: "Funnel", hidden: true }));
    expect(swap).toHaveBeenLastCalledWith(expect.any(URL), "push");
  });

  it("swaps for links to the same page only, and hands back the new page's data", async () => {
    const onswap = vi.fn();
    render(FilterBarHarness, { onswap });
    history.replaceState(null, "", "/records");

    await fireEvent.click(screen.getByRole("link", { name: "Clear filters" }));
    expect(swap).toHaveBeenCalledExactlyOnceWith(
      new URL("/records?view=grid", location.href),
      "push",
    );
    const other = new MouseEvent("click", { bubbles: true, cancelable: true });
    screen.getByRole("link", { name: "Builds" }).dispatchEvent(other);
    expect(other.defaultPrevented).toBe(false);

    const next = new DOMParser().parseFromString(
      `<div data-filter-bar="records" data-filter-data='["Trapdoor"]'></div>`,
      "text/html",
    );
    const url = new URL("/records?door_type=Trapdoor", location.href);
    window.dispatchEvent(new CustomEvent(PAGE_SWAP, { detail: { url, document: next } }));
    expect(onswap).toHaveBeenCalledWith(url, ["Trapdoor"]);
  });
});

describe("ResultsView", () => {
  it("shows skeletons only after 200 ms and marks the region busy", () => {
    vi.useFakeTimers();
    const { container } = render(ResultsView, {
      view: "cards",
      status: "loading",
      busyLabel: "Loading builds",
    });
    const region = screen.getByRole("region", { name: "Loading builds" });
    expect(region).toHaveAttribute("aria-busy", "true");
    expect(container.querySelector(".animate-pulse")).toBeNull();
    vi.advanceTimersByTime(200);
    return waitFor(() => expect(container.querySelector(".animate-pulse")).not.toBeNull());
  });
});

describe("SearchBox", () => {
  it("marks the field invalid and describes it with a rejected query's error", () => {
    render(SearchBox, {
      action: "/search",
      value: "colour:red",
      label: "Search",
      submitLabel: "Search",
      clearLabel: "Clear",
      error: "Unknown field colour.",
    });
    const field = screen.getByRole("searchbox", { name: "Search" });
    expect(field).toBeInvalid();
    expect(field).toHaveAccessibleDescription("Unknown field colour.");
  });
});

describe("ConfirmDialog", () => {
  const base = {
    title: "Revoke Laptop?",
    confirmLabel: "Revoke",
    cancelLabel: "Cancel",
    closeLabel: "Close",
    trigger: { label: "Revoke device" },
  };

  it("starts on Cancel for danger, and stays open while confirming and after a failure", async () => {
    const user = userEvent.setup();
    let fail: ((reason: Error) => void) | undefined;
    const onConfirm = vi.fn(() => new Promise<void>((_, reject) => (fail = reject)));
    const { rerender } = render(ConfirmDialog, { ...base, onConfirm });
    await user.click(screen.getByRole("button", { name: "Revoke device" }));
    const dialog = await screen.findByRole("dialog", { name: "Revoke Laptop?" });
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus(),
    );

    await user.click(within(dialog).getByRole("button", { name: "Revoke" }));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fail?.(new Error("conflict"));
    await rerender({ error: "It changed. Reload and try again." });
    expect(await screen.findByRole("alert")).toHaveTextContent("It changed.");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("checks typed confirmation, then closes and focuses afterConfirmFocus", async () => {
    const user = userEvent.setup();
    const target = document.createElement("button");
    document.body.append(target);
    const onConfirm = vi.fn(() => Promise.resolve());
    render(ConfirmDialog, {
      ...base,
      requireText: { label: "Type Laptop", expected: "Laptop", error: "Type the name exactly." },
      afterConfirmFocus: () => target,
      onConfirm,
    });
    await user.click(screen.getByRole("button", { name: "Revoke device" }));
    const field = await screen.findByRole("textbox", { name: "Type Laptop" });
    await waitFor(() => expect(field).toHaveFocus());
    await user.click(screen.getByRole("button", { name: "Revoke" }));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(field).toHaveAccessibleDescription("Type the name exactly.");

    await user.type(field, "Laptop{Enter}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(onConfirm).toHaveBeenCalledOnce();
    expect(target).toHaveFocus();
    target.remove();
  });
});

describe("MediaUploader", () => {
  it("moves focus to Undo after removing and back to Remove after undoing", async () => {
    const user = userEvent.setup();
    render(MediaHarness);
    await user.click(screen.getByRole("button", { name: "Remove front.png" }));
    const undo = screen.getByRole("button", { name: "Undo" });
    expect(undo).toHaveFocus();
    expect(undo).toHaveAccessibleDescription("front.png");
    await user.click(undo);
    expect(screen.getByRole("button", { name: "Remove front.png" })).toHaveFocus();
  });

  it("announces one summary a second after files finish", async () => {
    vi.useFakeTimers();
    render(MediaHarness);
    await fireEvent.click(screen.getByRole("button", { name: "Finish side" }));
    const status = screen.getAllByRole("status").at(-1);
    expect(status).toHaveTextContent(/^$/);
    vi.advanceTimersByTime(1000);
    await waitFor(() => expect(status).toHaveTextContent("2 ready, 0 failed"));
  });
});

describe("OneTimeSecret", () => {
  it("asks before leaving until the secret is acknowledged", async () => {
    const user = userEvent.setup();
    render(OneTimeSecret, {
      value: "secret",
      label: "Secret",
      warning: "Save it now.",
      copyLabels: { label: "Copy", copied: "Copied", failed: "Failed" },
      acknowledgeLabel: "I saved it",
    });
    const leave = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(leave()).toBe(true);
    await user.click(screen.getByRole("button", { name: "I saved it" }));
    expect(leave()).toBe(false);
  });
});

describe("RelatedLinks", () => {
  it("names its landmark and links each count with its label, zeros included", () => {
    render(RelatedLinks, {
      label: "Related to this build",
      items: [
        { label: "records held", count: "2", href: "/records?build=1" },
        { label: "versions", count: "0", href: "/builds/1/versions" },
      ],
    });
    const nav = screen.getByRole("navigation", { name: "Related to this build" });
    // The order is the contract: it stays fixed whatever the counts.
    const [held, versions] = within(nav).getAllByRole("link");
    expect(held).toHaveAccessibleName("records held 2");
    expect(versions).toHaveAccessibleName("versions 0");
    expect(versions).toHaveAttribute("href", "/builds/1/versions");
  });
});

describe("StepFlow", () => {
  it("focuses the step heading when the step changes, not on first render", async () => {
    const props = {
      label: "Merge",
      labels: { pending: "Not started", current: "Current", done: "Done", error: "Failed" },
      steps: [
        { id: "code", label: "Enter the code", status: "done" as const },
        { id: "review", label: "Review", status: "pending" as const },
      ],
    };
    const { rerender } = render(StepFlow, { ...props, current: "code" });
    expect(screen.getByRole("heading", { name: "Enter the code" })).not.toHaveFocus();
    await rerender({ ...props, current: "review" });
    const heading = screen.getByRole("heading", { name: "Review" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(screen.getByRole("listitem", { current: "step" })).toHaveTextContent("Review");
  });
});

describe("FlashNotice", () => {
  it("repeats its message into an empty status region once hydrated", async () => {
    vi.useFakeTimers();
    render(FlashNotice, { message: "Profile saved." });
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent(/^$/);
    vi.advanceTimersByTime(100);
    await waitFor(() => expect(status).toHaveTextContent("Profile saved."));
  });
});
