import { misalignedRows } from "@tests/support/alignment";
import { expect, test } from "@tests/support/test";

// A labelled field beside a lone button: as a plain row, the button sits level with the label
// instead of the box; inside a bordered card, it is the card's corner tool.
const row = (card: boolean) => `
  <div style="display: flex; gap: 12px; ${card ? "border: 1px solid; padding: 16px;" : ""}">
    <label style="display: grid; gap: 6px">Address <input style="height: 40px" /></label>
    <button style="height: 36px">Remove</button>
  </div>`;

test("finds a button level with a field's label, but not a card's corner tool", async ({
  page,
}) => {
  await page.setContent(row(false));
  expect(await misalignedRows(page)).toHaveLength(1);
  await page.setContent(row(true));
  expect(await misalignedRows(page)).toEqual([]);
});
