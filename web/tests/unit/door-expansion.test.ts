import { render, screen, within } from "@testing-library/svelte";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import ExpansionField from "@/features/submissions/ExpansionField.svelte";
import { readAxis, withAxis } from "@/features/submissions/expansion";
import type { DoorParameterization } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

describe("withAxis", () => {
  it("fixes the axes a new range leaves unstated at the measured opening", () => {
    // Unstated, the evaluator reads the height as unknown and the depth as one block.
    const doc = withAxis(null, "width", readRange(), [2, 3, 2]);
    expect(readAxis(doc, "width")).toMatchObject({ kind: "adjustable", minimum: 2 });
    expect(readAxis(doc, "height")).toEqual({ kind: "fixed", size: 3 });
    expect(readAxis(doc, "depth")).toEqual({ kind: "fixed", size: 2 });
  });

  it("keeps the source's quotes and other parameters when an axis changes", () => {
    const source: DoorParameterization = {
      raw_description: "any width, slices of 2",
      parameters: [{ name: "n", minimum: 1 }],
      branches: [{ opening_width: "2n", opening_height: "3", volume: "n * 10" }],
    };
    const doc = withAxis(source, "height", { kind: "fixed", size: 4 });
    expect(doc).toMatchObject({
      raw_description: "any width, slices of 2",
      parameters: [{ name: "n" }],
      branches: [{ opening_width: "2n", opening_height: "4", volume: "n * 10" }],
    });
  });

  it("returns null once only fixed sizes are left, meaning one size", () => {
    const doc = withAxis(null, "width", readRange(), [2, 3, 1]);
    expect(withAxis(doc, "width", { kind: "fixed", size: 2 })).toBeNull();
  });
});

function readRange() {
  return {
    kind: "adjustable",
    parameter: "w",
    minimum: 2,
    maximum_kind: "unbounded",
    maximum: null,
    step: 1,
  } as const;
}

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
    expect(readAxis(doc, "height")).toEqual({ kind: "fixed", size: 3 });
  });

  it("holds back a largest size the steps can't reach, and says why", async () => {
    const range = { ...readRange(), maximum_kind: "finite", maximum: 6, step: 2 } as const;
    const { onedit, onerror } = setup(withAxis(null, "width", range, [2, 3, 1]));
    const to = screen.getByRole("textbox", { name: m.draftExpansionTo() });
    await userEvent.clear(to);
    await userEvent.type(to, "7");
    await userEvent.tab();
    expect(onerror).toHaveBeenLastCalledWith(m.draftExpansionUnreachable());
    expect(onedit).not.toHaveBeenCalled();
  });

  it("shows the title the facts give and whether they cover the schematic", async () => {
    setup(withAxis(null, "width", readRange(), [2, 3, 1]));
    expect(await screen.findByText(m.draftExpansionTitle({ title: "2+ wide" }))).toBeTruthy();
    expect(screen.getByText(m.draftExpansionSampleSupported())).toBeTruthy();
  });
});
