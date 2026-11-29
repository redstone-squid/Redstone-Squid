import { afterEach, expect, it, vi } from "vitest";

afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

it("places unanchored menus below their trigger or flips them above near the viewport edge", async () => {
  vi.spyOn(CSS, "supports").mockReturnValue(false);
  await import("@/ui/overlays/dropdown-position");
  const trigger = document.createElement("button");
  const menu = document.createElement("div");
  menu.setAttribute("popover", "auto");
  menu.dataset.align = "start";
  document.body.append(trigger, menu);
  const bounds = vi.spyOn(trigger, "getBoundingClientRect");
  bounds.mockReturnValue(new DOMRect(20, 30, 40, 10));
  vi.spyOn(menu, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 100, 50));

  menu.dispatchEvent(Object.assign(new Event("toggle"), { newState: "closed" }));
  expect(menu.style.inset).toBe("");
  menu.dispatchEvent(Object.assign(new Event("toggle"), { newState: "open" }));
  expect(menu.style.inset).toBe("46px auto auto 20px");

  bounds.mockReturnValue(new DOMRect(innerWidth - 10, innerHeight - 20, 40, 10));
  menu.dataset.align = "end";
  menu.dispatchEvent(Object.assign(new Event("toggle"), { newState: "open" }));
  expect(menu.style.inset).toBe(`${innerHeight - 76}px auto auto ${innerWidth - 100}px`);
});
