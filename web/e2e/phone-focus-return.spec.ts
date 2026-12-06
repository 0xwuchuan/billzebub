import { expect, test, type Locator } from "@playwright/test";

async function expectFocusReturns(opener: Locator, close: () => Promise<void>) {
  await close();
  await expect(opener).toBeFocused();
}

test.describe("390 sheets hand focus back to the opener", () => {
  test("config, add and payment sheets", async ({ page }) => {
    await page.goto("/?data=one#/accounts");
    await expect(page.getByRole("button", { name: "Cards" })).toBeVisible();

    const card = page
      .getByRole("button", { name: /Citi PremierMiles/ })
      .first();
    await card.tap();
    await expect(page.getByLabel("Name")).toBeVisible();
    await expectFocusReturns(card, () => page.keyboard.press("Escape"));
    expect(
      await page.evaluate(() =>
        document.querySelector(".stage")?.hasAttribute("inert"),
      ),
    ).toBe(false);

    const add = page.getByRole("button", { name: /^\+ Add card/ });
    await add.tap();
    await expect(page.getByLabel("Name")).toBeVisible();
    await expectFocusReturns(add, () => page.keyboard.press("Escape"));

    await page.getByRole("button", { name: "Payments" }).tap();
    const row = page
      .locator(".payment-row")
      .filter({ hasText: "Citi Rewards" })
      .locator(".payment-main");
    await row.tap();
    await expect(page.getByLabel("Paid amount")).toBeVisible();
    await expectFocusReturns(row, () => page.keyboard.press("Escape"));
  });
});
