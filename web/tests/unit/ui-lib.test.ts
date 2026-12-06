import { afterEach, describe, expect, it, vi } from "vitest";

import { focusAfterRemoval, focusTarget } from "@/ui/lib/focus";
import { PAGE_SWAP, swapPage } from "@/ui/lib/page-swap";
import { pageQueryClient } from "@/ui/lib/query-client";

describe("focus", () => {
  function list(count: number): HTMLButtonElement[] {
    const heading = document.createElement("h2");
    const buttons = Array.from({ length: count }, () => document.createElement("button"));
    document.body.replaceChildren(heading, ...buttons);
    return buttons;
  }

  it.each([
    ["the next item", 3, 1, 1],
    ["the previous item when the last was removed", 2, 2, 1],
  ])("moves to %s after a removal", (_case, remaining, index, expected) => {
    const controls = list(remaining);
    focusAfterRemoval(controls, index, document.querySelector("h2"));
    expect(document.activeElement).toBe(controls[expected]);
  });

  it("moves to the heading when the list is empty, without adding it to the tab order", () => {
    list(0);
    const heading = document.querySelector("h2");
    focusAfterRemoval([], 0, heading);
    expect(document.activeElement).toBe(heading);
    expect(heading?.tabIndex).toBe(-1);
  });

  it("keeps a focusable target's own tab order", () => {
    const [button] = list(1);
    if (!button) throw new Error("no button");
    focusTarget(button);
    expect(button.hasAttribute("tabindex")).toBe(false);
  });
});

describe("page query client", () => {
  it("shares one client between a page's islands", () => {
    expect(pageQueryClient()).toBe(pageQueryClient());
  });

  it("retries a server failure but not a client error, and never a write", () => {
    const options = pageQueryClient().getDefaultOptions();
    const retry = options.queries?.retry;
    if (typeof retry !== "function") throw new TypeError("retry is not a policy");
    expect(retry(0, Object.assign(new Error("down"), { status: 503 }))).toBe(true);
    expect(retry(0, Object.assign(new Error("missing"), { status: 404 }))).toBe(false);
    expect(retry(2, new TypeError("network"))).toBe(false);
    expect(options.mutations?.retry).toBe(false);
  });
});

describe("page swap", () => {
  it("replaces each marked region with the new page's, records the landing URL and tells listeners", async () => {
    const region = (name: string, text: string) => {
      const element = document.createElement("div");
      element.dataset.swap = name;
      element.textContent = text;
      return element;
    };
    const kept = document.createElement("input");
    document.body.replaceChildren(region("results", "Old"), kept, region("tabs", "Old tabs"));
    kept.focus();
    const page = `<title>Doors</title><div data-swap="tabs">New tabs</div><div data-swap="results"><p>New</p></div>`;
    // The server dropped a blank field with a redirect, so the page lands elsewhere.
    const response = Object.defineProperty(new Response(page), "url", {
      value: new URL("/records?pattern=a", location.href).href,
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
    const heard = vi.fn();
    addEventListener(PAGE_SWAP, heard);

    await swapPage(new URL("/records?pattern=a&creator=", location.href), "push");

    expect(document.body.textContent).toBe("NewNew tabs");
    expect(document.activeElement).toBe(kept);
    expect(location.pathname + location.search).toBe("/records?pattern=a");
    expect(document.title).toBe("Doors");
    expect(heard).toHaveBeenCalledOnce();
    removeEventListener(PAGE_SWAP, heard);
  });
});
