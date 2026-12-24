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

function given<T>(value: T | undefined): T {
  if (value === undefined) throw new Error("The fixture is missing a value this test needs.");
  return value;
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

  it("edits a variant by formula without changing the one it was copied from", async () => {
    const first = {
      ...given(saved.branches?.[0]),
      evidence: ["Widens by one"],
      timings: [{ method: "opening" as const, expression: "w+4", unit: "game_tick" as const }],
    };
    const props = { label: "Other sizes", measured: [2, 3, 1] as [number, number, number], review };
    const onerror = vi.fn();
    const onedit = vi.fn();
    const { rerender } = render(ExpansionField, {
      ...props,
      value: { ...saved, branches: [first] },
      onedit,
      onerror,
    });
    const edited = () => onedit.mock.lastCall?.[0] as DoorParameterization;
    await userEvent.click(screen.getByRole("button", { name: m.draftExpansionAddVariant() }));
    expect(edited().branches).toEqual([
      first,
      { ...first, label: null, evidence: [], completions: [] },
    ]);
    await rerender({ value: edited() });
    // The axes above can't show one range for two variants.
    const second = within(
      screen.getByRole("group", { name: m.draftExpansionVariant({ number: 2 }) }),
    );
    const type = async (name: string, text: string) => {
      const input = second.getByRole("textbox", { name });
      await userEvent.clear(input);
      if (text !== "") await userEvent.type(input, text);
      await userEvent.tab();
      await rerender({ value: edited() });
    };
    await type(m.draftExpansionCondition(), "w > 4");
    await type(m.draftExpansionVolume(), "w*9");
    await type(m.draftExpansionTimingFormula(), "w+6");
    expect(edited().branches).toEqual([
      first,
      expect.objectContaining({
        domain: "w > 4",
        volume: "w*9",
        timings: [{ method: "opening", expression: "w+6", unit: "game_tick" }],
      }),
    ]);
    // A timing without a formula isn't sent.
    await type(m.draftExpansionTimingFormula(), "");
    expect(edited().branches?.[1]?.timings).toEqual([]);

    await userEvent.click(
      screen.getByRole("button", { name: m.draftExpansionRemoveVariant({ number: 2 }) }),
    );
    expect(edited().branches).toEqual([first]);
  });

  it("holds back a parameter until its name and sizes can be read", async () => {
    const { onedit, onerror } = setup({
      ...saved,
      branches: [{ ...saved.branches?.[0], volume: "w*n" }],
    });
    await userEvent.click(screen.getByText(m.draftExpansionFormulas()));
    await userEvent.click(screen.getByRole("button", { name: m.draftExpansionAddParameter() }));
    const row = within(screen.getByRole("group", { name: m.draftExpansionParameterRow({ n: 1 }) }));
    const type = async (name: string, text: string) => {
      const input = row.getByRole("textbox", { name });
      await userEvent.clear(input);
      await userEvent.type(input, text);
      await userEvent.tab();
    };
    onedit.mockClear();
    await type(m.draftExpansionParameterName(), "w");
    expect(screen.getByText(m.draftExpansionNameTaken())).toBeVisible();
    await type(m.draftExpansionParameterName(), "n");
    onedit.mockClear();
    await type(m.draftExpansionTo(), "lots");
    expect(onerror).toHaveBeenLastCalledWith(m.draftExpansionLargestInvalid());
    expect(onedit).not.toHaveBeenCalled();
    await type(m.draftExpansionTo(), m.draftExpansionNoLimitValue());
    await type(m.draftExpansionSteps(), "2, 4");
    expect((onedit.mock.lastCall?.[0] as DoorParameterization).parameters).toEqual([
      given(saved.parameters?.[0]),
      expect.objectContaining({
        name: "n",
        minimum: 1,
        maximum_kind: "unbounded",
        maximum: null,
        repeating_steps: [2, 4],
      }),
    ]);
  });

  it("shows the title the facts give and whether they cover the schematic", async () => {
    setup(saved);
    expect(await screen.findByText(m.draftExpansionTitle({ title: "2+ wide" }))).toBeTruthy();
    expect(screen.getByText(m.draftExpansionSampleSupported())).toBeTruthy();
  });
});
