import { render, screen, within } from "@testing-library/svelte";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import ExpansionField from "@/features/submissions/ExpansionField.svelte";
import { readAxis } from "@/features/submissions/expansion";
import type { DoorParameterization } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

const saved: DoorParameterization = {
  parameters: [{ name: "w", minimum: 2, maximum_kind: "unbounded", repeating_steps: [1] }],
  branches: [{ opening_width: "w", opening_height: "3", opening_depth: "1" }],
};

describe("ExpansionField", () => {
  const review = vi.fn(() =>
    Promise.resolve({ title: "2+ wide", sample: "supported" as const, diagnostics: [] }),
  );

  function setup(value: DoorParameterization | null) {
    const onedit = vi.fn();
    const onerror = vi.fn();
    render(ExpansionField, {
      label: "Other sizes",
      value,
      measured: [2, 3, 1],
      review,
      onedit,
      onerror,
    });
    return { onedit, onerror };
  }

  it("makes an axis adjustable from the measured size", async () => {
    const { onedit } = setup(null);
    const width = screen.getByRole("group", {
      name: m.draftExpansionAxisKind({ axis: m.draftExpansionWidth() }),
    });
    await userEvent.click(within(width).getByRole("radio", { name: m.draftExpansionAdjustable() }));
    const doc = onedit.mock.lastCall?.[0] as DoorParameterization;
    expect(readAxis(doc, "width")).toMatchObject({ kind: "adjustable", minimum: 2 });
    expect(doc).toMatchObject({ measured: [2, 3, 1] });
  });

  it("holds back a largest size the steps can't reach, and says why", async () => {
    const range = {
      name: "w",
      minimum: 2,
      maximum_kind: "finite" as const,
      maximum: 6,
      repeating_steps: [2],
    };
    const { onedit, onerror } = setup({ ...saved, parameters: [range] });
    const to = screen.getByRole("textbox", { name: m.draftExpansionTo() });
    await userEvent.clear(to);
    await userEvent.type(to, "7");
    await userEvent.tab();
    expect(onerror).toHaveBeenLastCalledWith(m.draftExpansionUnreachable());
    expect(onedit).not.toHaveBeenCalled();

    // Saving another axis still reports the size held back, so it can't be submitted without it.
    const axis = (name: string, kind: string) =>
      within(
        screen.getByRole("group", { name: m.draftExpansionAxisKind({ axis: name }) }),
      ).getByRole("radio", { name: kind });
    await userEvent.click(axis(m.draftExpansionHeight(), m.draftExpansionAdjustable()));
    expect(onedit).toHaveBeenCalled();
    expect(onerror).toHaveBeenLastCalledWith(m.draftExpansionUnreachable());
    onerror.mockClear();
    await userEvent.click(axis(m.draftExpansionWidth(), m.draftExpansionFixed()));
    expect(onerror).not.toHaveBeenCalled();
  });

  it("shows the title the facts give and whether they cover the schematic", async () => {
    setup(saved);
    expect(await screen.findByText(m.draftExpansionTitle({ title: "2+ wide" }))).toBeTruthy();
    expect(screen.getByText(m.draftExpansionSampleSupported())).toBeTruthy();
  });
});
