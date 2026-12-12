import { expect, type Locator, type Page } from "@playwright/test";

/** Dev-only chrome (feedback toolbar, demo-data switch) floats over the 390 bulk bar. */
export async function hideDevToolbar(page: Page): Promise<void> {
  await page.addStyleTag({
    content:
      "[data-agentation-root], [data-agentation-root] *, .dev-fixture-switch { visibility: hidden !important; }",
  });
}

/** Opens Transactions, ticks the first row, and returns the bulk bar's primary button. */
export async function openBulkBar(page: Page): Promise<Locator> {
  await page.goto("/?data=one#/transactions");
  await hideDevToolbar(page);
  await page.locator("label.tx-check input").first().check({ force: true });
  const apply = page
    .locator(".bulk-bar .btn-primary")
    .filter({ hasText: "Apply Category" });
  await expect(apply).toBeVisible();
  return apply;
}

export async function pickBulkCategory(page: Page): Promise<void> {
  const select = page.getByLabel("Bulk Category");
  const value = await select.locator("option").nth(1).getAttribute("value");
  if (value === null) {
    throw new Error("no category option");
  }
  await select.selectOption(value);
}
