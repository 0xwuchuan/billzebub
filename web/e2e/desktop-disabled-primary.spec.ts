import { expect, test } from "@playwright/test";
import { openBulkBar, pickBulkCategory } from "./bulk-selection";
import { paintedPaint } from "./painted-contrast";

test.describe("1440 disabled primary buttons stay distinct from enabled", () => {
  test("bulk bar Apply Category is disabled-styled until a category is picked", async ({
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

  test("drawer Categorize under a bulk selection is distinct when disabled", async ({
    page,
  }) => {
    await openBulkBar(page);
    await page.locator("button.tx-row-main").first().click();
    const categorize = page
      .locator(".drawer .btn-primary, .tx-detail .btn-primary")
      .filter({ hasText: "Categorize" })
      .first();
    await expect(categorize).toBeVisible();
    await expect(page.locator(".tx-page.has-bulk")).toHaveCount(1);
    await expect(categorize).toBeDisabled();
    const disabled = await paintedPaint(categorize);
    const disabledShot = await categorize.screenshot();
    expect(disabled.ratio).toBeGreaterThanOrEqual(4.5);

    const trigger = page
      .locator(".drawer .cat-picker-trigger, .tx-detail .cat-picker-trigger")
      .first();
    await trigger.click();
    await page.locator(".cat-picker-option").first().click();
    await expect(categorize).toBeEnabled();
    await page.mouse.move(0, 0);
    await expect
      .poll(async () => (await categorize.screenshot()).equals(disabledShot))
      .toBe(false);
    const enabled = await paintedPaint(categorize);
    expect(disabled.label).not.toBe(enabled.label);
  });
});
