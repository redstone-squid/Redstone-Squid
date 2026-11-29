import { fireEvent, render, screen } from "@testing-library/svelte";
import { expect, it, vi } from "vitest";
import RecordFilters from "@/features/catalogue/RecordFilters.svelte";
import { readRecordsState } from "@/features/catalogue/records-route";
import * as m from "@/locales/messages.gen";

const choices = {
  kinds: {},
  criteria: {},
  door_sizes: [
    { width: 1, height: 1, depth: 1, categories: 3 },
    { width: 24, height: 2, depth: 1, categories: 1 },
  ],
  tags: [{ slug: "flush", name: "Flush", categories: 5 }],
};

it("keeps selected tags and offers size filters only when doors have openings", async () => {
  const url = new URL("https://catalogue.test/records?tag=flush");
  const { rerender } = render(RecordFilters, {
    url,
    state: readRecordsState(url.searchParams),
    choices,
  });
  await fireEvent.click(screen.getByText(m.recordsTagsFilter()));
  expect(
    screen.getByRole("button", {
      name: m.recordsRemoveTag({ tag: m.recordsTagChoice({ name: "Flush", count: 5 }) }),
    }),
  ).toBeInTheDocument();
  expect(screen.getByText(m.doorSizeMore())).toBeInTheDocument();
  await rerender({
    url,
    state: readRecordsState(new URLSearchParams("kind=extender")),
    choices: { ...choices, tags: [] },
  });
  expect(screen.queryByText(m.recordsTagsFilter())).toBeNull();
  expect(screen.queryByText(m.doorSizeMore())).toBeNull();
});

it("drags across the opening grid, clamps to its edge and submits open-ended bounds once", async () => {
  const url = new URL("https://catalogue.test/records?min_height=1");
  const { container } = render(RecordFilters, {
    url,
    state: readRecordsState(url.searchParams),
    choices,
  });
  const grid = container.querySelector<HTMLElement>("[data-heat]");
  const start = grid?.querySelector<HTMLElement>('[data-x="1"][data-y="2"]');
  const end = grid?.querySelector<HTMLElement>('[data-x="21"][data-y="1"]');
  const form = grid?.closest("form");
  if (!grid || !start || !end || !form) throw new Error("Missing opening grid");
  vi.spyOn(start, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 10, 10));
  vi.spyOn(end, "getBoundingClientRect").mockReturnValue(new DOMRect(200, 10, 10, 10));
  const submit = vi.spyOn(form, "requestSubmit").mockImplementation(() => undefined);
  grid.setPointerCapture = vi.fn();
  await fireEvent.pointerDown(grid, { pointerType: "touch", clientX: 5, clientY: 5 });
  await fireEvent.pointerUp(grid);
  expect(submit).not.toHaveBeenCalled();
  await fireEvent.pointerMove(grid, { clientX: -1, clientY: 5 });
  await fireEvent.pointerDown(grid, { pointerType: "mouse", clientX: 5, clientY: 5, button: 0 });
  await fireEvent.pointerMove(grid, { clientX: 240, clientY: 25 });
  expect(start).toHaveAttribute("data-chosen");
  expect(end).toHaveAttribute("data-chosen");
  await fireEvent.pointerUp(grid);
  await fireEvent.click(end);
  expect(submit).toHaveBeenCalledTimes(1);
  expect(Object.fromEntries(new FormData(form))).toMatchObject({
    min_width: "1",
    max_width: "",
    min_height: "1",
    max_height: "2",
  });

  await fireEvent.click(start);
  await fireEvent.click(end, { shiftKey: true });
  expect(submit).toHaveBeenCalledTimes(3);
  expect(Object.fromEntries(new FormData(form))).toMatchObject({
    min_width: "1",
    max_width: "",
    min_height: "1",
    max_height: "2",
  });
});
