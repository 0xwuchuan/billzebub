import { expect, test } from "@playwright/test";

test.describe("390 account sheets", () => {
  test("tapping a field inside config, add, and payment sheets focuses it", async ({
    page,
  }) => {
    await page.goto("/?data=one#/accounts");
    await expect(page.getByRole("button", { name: "Cards" })).toBeVisible();

    await page
      .getByRole("button", { name: /Citi PremierMiles/ })
      .first()
      .tap();
    const name = page.getByLabel("Name");
    await expect(name).toBeVisible();
    await name.tap();
    await expect(name).toBeFocused();
    expect(await name.evaluate((el) => el.closest("[inert]") !== null)).toBe(
      false,
    );
    await name.fill("Renamed PremierMiles");
    await expect(name).toHaveValue("Renamed PremierMiles");
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Discard" }).tap();
    await expect(name).toHaveCount(0);

    await page.getByRole("button", { name: /^\+ Add card/ }).tap();
    const addName = page.getByLabel("Name");
    await expect(addName).toBeVisible();
    await addName.tap();
    await expect(addName).toBeFocused();
    expect(await addName.evaluate((el) => el.closest("[inert]") !== null)).toBe(
      false,
    );
    await addName.fill("New card");
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Discard" }).tap();

    await page.getByRole("button", { name: "Payments" }).tap();
    await expect(
      page.getByRole("heading", { name: "Needs attention" }),
    ).toBeVisible();
    await page
      .locator(".payment-row")
      .filter({ hasText: "Citi Rewards" })
      .getByRole("button")
      .first()
      .tap();
    const amount = page.getByLabel("Paid amount");
    await expect(amount).toBeVisible();
    await amount.tap();
    await expect(amount).toBeFocused();
    expect(await amount.evaluate((el) => el.closest("[inert]") !== null)).toBe(
      false,
    );
    await amount.fill("12.00");
    await expect(amount).toHaveValue("12.00");
  });
});
