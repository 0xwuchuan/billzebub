import { expect, test } from "@playwright/test";
import { openBulkBar, pickBulkCategory } from "./bulk-selection";
import { paintedPaint } from "./painted-contrast";

test.describe("390 disabled bulk bar primary", () => {
  test("Apply Category is disabled-styled until a category is picked", async ({
    page,
  }) => {
    const apply = await openBulkBar(page);
    await expect(apply).toBeDisabled();
    const disabledShot = await apply.screenshot();
    const disabled = await paintedPaint(apply);
    // Not the enabled cyan fill, and the label is legible.
    expect(disabled.fill).not.toBe("#3aa99f");
    expect(disabled.ratio).toBeGreaterThanOrEqual(4.5);

    await pickBulkCategory(page);
    await expect(apply).toBeEnabled();
    // The fill eases in; wait for it to settle before sampling.
    await expect
      .poll(async () => (await paintedPaint(apply)).fill)
      .toBe("#3aa99f");
    expect((await apply.screenshot()).equals(disabledShot)).toBe(false);
  });
});
